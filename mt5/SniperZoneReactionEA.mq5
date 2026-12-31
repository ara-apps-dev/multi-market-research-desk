#property copyright "Multi-Market Desk"
#property version "1.09"
#property description "BTCUSD/XAUUSD: M15 zones, closed M1 reactions, DEMO auto entry"
#property strict

#include <Trade/Trade.mqh>

input bool   InpAutoTradeEnabled=true;   // auto entry on DEMO only
input bool   InpKillSwitch=false;        // true = block new entries
input double InpDailyLossLimitUSD=10.0;  // hard daily net loss cap
input double InpRiskPerTradePct=10.0;    // per-trade equity risk cap
input double InpRewardRisk=2.0;          // take-profit multiple of entry risk
input long   InpAllowedDemoLogin=107098587; // verified FBS-Demo allowlist
input string InpAllowedDemoServer="FBS-Demo";
input double InpMaxSpreadBTC=30.0;       // BTCUSD max spread, price distance
input double InpMaxSpreadXAU=0.60;       // XAUUSD max spread, price distance

#include "SniperAccountReport.mqh"
#include "SniperLimitPreview.mqh"

const string PREFIX="MM_ZONE_REACTION_";
const int M15_COUNT=40;
const int M1_COUNT=8;
const long MMSZ_MAGIC=20261232;
datetime g_last_logged=0;
int g_candidate_day=-1,g_candidates=0,g_neck_candidates=0;
string g_last_side="",g_last_band="",g_last_reference="",g_last_close="";
string g_order_status="Belum ada pemeriksaan";
string g_quote_view="",g_touch_view="",g_first_limit="",g_first_reason="";
string g_zr_last_check="",g_zr_plan="";
datetime g_zr_checked=0;
CTrade g_trade;

struct ReactionZone
  {
   int side;
   double low,high;
   datetime ready;
  };

bool ClosedRates(ENUM_TIMEFRAMES frame,int count,MqlRates &bars[])
  {
   ArraySetAsSeries(bars,true);
   if(CopyRates(_Symbol,frame,1,count,bars)!=count) return false;
   int seconds=PeriodSeconds(frame);
   if(bars[0].time+seconds!=iTime(_Symbol,frame,0)) return false;
   if(frame==PERIOD_M1)
      for(int i=1;i<count;i++)
         if(bars[i-1].time-bars[i].time!=seconds) return false;
   return true;
  }

void AddActiveZone(const MqlRates &m15[],int pivot,int side,double range,ReactionZone &zones[])
  {
   double edge=side==1?m15[pivot].low:m15[pivot].high;
   double low=edge-0.10*range, high=edge+0.10*range;
   // Level is known only after the two confirming candles have closed.
   double departure=side==1?MathMax(m15[pivot-1].close,m15[pivot-2].close)-edge:
                            edge-MathMin(m15[pivot-1].close,m15[pivot-2].close);
   if(departure<range) return;
   for(int i=pivot-3;i>=0;i--)
      if(side==1?m15[i].close<=low:m15[i].close>=high) return;
   int size=ArraySize(zones);
   ArrayResize(zones,size+1);
   zones[size].side=side;
   zones[size].low=low;
   zones[size].high=high;
   zones[size].ready=m15[pivot-2].time+900;
  }

void MapReactionZones(const MqlRates &m15[],ReactionZone &zones[])
  {
   for(int i=2;i<M15_COUNT-8;i++)
     {
      if(m15[i-2].time-m15[i+2].time!=4*900) continue;
      double range=0;
      for(int j=i+1;j<=i+8;j++) range+=m15[j].high-m15[j].low;
      range/=8;
      if(range<=0) continue;
      if(m15[i].low<m15[i-1].low && m15[i].low<m15[i+1].low &&
         m15[i].low<m15[i-2].low && m15[i].low<m15[i+2].low)
         AddActiveZone(m15,i,1,range,zones);
      if(m15[i].high>m15[i-1].high && m15[i].high>m15[i+1].high &&
         m15[i].high>m15[i-2].high && m15[i].high>m15[i+2].high)
         AddActiveZone(m15,i,-1,range,zones);
     }
  }

bool Touches(const ReactionZone &zone,const MqlRates &bar)
  {
   return bar.time>=zone.ready && bar.low<=zone.high && bar.high>=zone.low;
  }

#include "ZoneReactionNeckline.mqh"

string Reaction(const ReactionZone &zone,const MqlRates &m1[])
  {
   const MqlRates bar=m1[0];
   const double span=bar.high-bar.low;
   if(!Touches(zone,bar) || Touches(zone,m1[1]) || span<=0) return "";
   const int side=zone.side;
   double sweep=side==1?m1[1].low:m1[1].high;
   for(int i=2;i<=5;i++)
      sweep=side==1?MathMin(sweep,m1[i].low):MathMax(sweep,m1[i].high);
   double edge=side==1?MathMax(zone.high,sweep):MathMin(zone.low,sweep);
   if(side*(bar.close-edge)<=0 || side*(bar.close-bar.open)<=0) return "";
   double wick=side==1?MathMin(bar.open,bar.close)-bar.low:bar.high-MathMax(bar.open,bar.close);
   bool swept=side==1?bar.low<sweep:bar.high>sweep;
   if(swept && wick>=0.35*span) return "Sweep dan reclaim M1";
   return "";
  }

bool IsDemoAccount()
  {
   return AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO;
  }

string AutoLabel()
  {
   if(!InpAutoTradeEnabled) return "AUTO OFF";
   if(InpKillSwitch) return "KILL SWITCH";
   if(!MQLInfoInteger(MQL_TESTER) && !TerminalInfoInteger(TERMINAL_CONNECTED)) return "MT5 TERPUTUS";
   if(!IsDemoAccount()) return "BUKAN DEMO";
   if(InpAllowedDemoLogin<=0 || AccountInfoInteger(ACCOUNT_LOGIN)!=InpAllowedDemoLogin ||
      AccountInfoString(ACCOUNT_SERVER)!=InpAllowedDemoServer ||
      AccountInfoString(ACCOUNT_CURRENCY)!="USD") return "AKUN DI LUAR PROFIL";
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) ||
      !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) ||
      !MQLInfoInteger(MQL_TRADE_ALLOWED)) return "ALGO OFF";
   return "AUTO DEMO";
  }

bool JournalEvent(const string event_type,const string detail)
  {
   string file="sniper_zone_reaction_events.csv";
   int handle=FileOpen(file,FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_SHARE_READ,',');
   if(handle==INVALID_HANDLE)
      handle=FileOpen(file,FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(handle==INVALID_HANDLE)
     {
      Print("SniperZoneReactionEA: journal open failed, error ",GetLastError());
      return false;
     }
   if(FileSize(handle)==0)
      FileWrite(handle,"schema","event_type","utc_epoch","account_login",
                "server","account_mode","symbol","detail");
   FileSeek(handle,0,SEEK_END);
   int mode=(int)AccountInfoInteger(ACCOUNT_TRADE_MODE);
   string mode_text=mode==ACCOUNT_TRADE_MODE_DEMO?"DEMO"
                    :(mode==ACCOUNT_TRADE_MODE_REAL?"REAL":"UNKNOWN");
   FileWrite(handle,"sniper-event-v1",event_type,(long)TimeGMT(),
             (long)AccountInfoInteger(ACCOUNT_LOGIN),AccountInfoString(ACCOUNT_SERVER),
             mode_text,_Symbol,detail);
   FileFlush(handle);
   FileClose(handle);
   return true;
  }

bool DailyNetLoss(double &net)
  {
   net=0.0;
   datetime now=TimeTradeServer();
   if(now<=0) now=TimeGMT();
   datetime day_start=StringToTime(TimeToString(now,TIME_DATE));
   if(day_start<=0 || !HistorySelect(day_start,now)) return false;
   for(int i=0;i<HistoryDealsTotal();i++)
     {
      ulong deal=HistoryDealGetTicket(i);
      if(deal==0) continue;
      net+=HistoryDealGetDouble(deal,DEAL_PROFIT)
           +HistoryDealGetDouble(deal,DEAL_COMMISSION)
           +HistoryDealGetDouble(deal,DEAL_SWAP)
           +HistoryDealGetDouble(deal,DEAL_FEE);
     }
   return true;
  }

bool TryZoneReactionEnter(int side,double stop_raw,datetime signal_bar,string evidence)
  {
   g_zr_last_check=evidence;
   g_zr_checked=TimeGMT();
   g_zr_plan="";
   string reason="";
   if(signal_bar<=0) reason="INVALID_SIGNAL_BAR";
   else if(!InpAutoTradeEnabled) reason="AUTO_OFF";
   else if(InpKillSwitch) reason="KILL_SWITCH";
   else if(!IsDemoAccount()) reason="ACCOUNT_NOT_DEMO";
   else if(InpAllowedDemoLogin<=0 ||
           AccountInfoInteger(ACCOUNT_LOGIN)!=InpAllowedDemoLogin) reason="ACCOUNT_LOGIN_NOT_ALLOWLISTED";
   else if(AccountInfoString(ACCOUNT_SERVER)!=InpAllowedDemoServer) reason="SERVER_MISMATCH";
   else if(AccountInfoString(ACCOUNT_CURRENCY)!="USD") reason="ACCOUNT_CURRENCY_NOT_USD";
   else if(_Symbol!="BTCUSD" && _Symbol!="XAUUSD") reason="SYMBOL_NOT_ALLOWLISTED";
   else if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) ||
           !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) ||
           !MQLInfoInteger(MQL_TRADE_ALLOWED)) reason="ALGO_TRADING_OR_ACCOUNT_TRADE_DISABLED";
   else if(PositionsTotal()>0 || OrdersTotal()>0) reason="POSITION_OR_ORDER_EXISTS";
   else if(side!=1 && side!=-1) reason="BAD_DIRECTION";

   string gv=PREFIX+"LAST_BAR_"+_Symbol;
   if(reason=="" && GlobalVariableCheck(gv) &&
      (datetime)(long)GlobalVariableGet(gv)>=signal_bar) reason="DUPLICATE_SIGNAL_BAR";

   double net_today=0,daily_left=0;
   if(reason=="" && !DailyNetLoss(net_today)) reason="DAILY_HISTORY_UNAVAILABLE";
   if(reason=="" && net_today<=-InpDailyLossLimitUSD) reason="DAILY_LOSS_LIMIT";
   if(reason=="") daily_left=InpDailyLossLimitUSD-MathMax(0,-net_today);

   MqlTick quote={};
   datetime server_now=TimeTradeServer();
   if(reason=="" && (!SymbolInfoTick(_Symbol,quote) || quote.time<=0 ||
                     server_now<quote.time || server_now-quote.time>10)) reason="STALE_QUOTE";
   double bid=quote.bid, ask=quote.ask;
   double point=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double tick_value=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_VALUE_LOSS);
   double vmin=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double vmax=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX);
   double vstep=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   int stops=(int)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double max_spread=_Symbol=="XAUUSD"?InpMaxSpreadXAU:InpMaxSpreadBTC;
   if(reason=="" && (bid<=0 || ask<=bid || point<=0 || tick<=0 || tick_value<=0))
      reason="INVALID_QUOTE_OR_SPEC";
   if(reason=="" && ask-bid>max_spread) reason="SPREAD_TOO_WIDE";
   if(reason=="" && (vmin<=0 || vmax<=0 || vstep<=0)) reason="INVALID_VOLUME_SPEC";
   double lots=vmin;
   if(reason=="" && (lots<vmin || lots>vmax ||
                     MathAbs(lots/vstep-MathRound(lots/vstep))>1e-6)) reason="VOLUME_OUTSIDE_BROKER_LIMITS";

   double entry=side==1?ask:bid;
   double stop=stop_raw, tp=0;
   if(reason=="")
     {
      double spread=ask-bid;
      if(side==1)
        {
         stop=MathFloor(stop/tick)*tick;
         tp=entry+InpRewardRisk*(entry-stop);
         tp=MathFloor(tp/tick)*tick;
        }
      else
        {
         stop=MathCeil((stop+spread+tick)/tick)*tick;
         tp=entry-InpRewardRisk*(stop-entry);
         tp=MathCeil(tp/tick)*tick;
        }
      stop=NormalizeDouble(stop,_Digits);
      tp=NormalizeDouble(tp,_Digits);
     }
   if(reason=="" && (entry<=0 || stop<=0 || tp<=0)) reason="INVALID_STOPS";
   double min_stop=MathMax(tick,stops*point);
   if(reason=="" && (side*(tp-entry)<=min_stop || side*(entry-stop)<=min_stop))
      reason="STOPS_TOO_CLOSE_OR_WRONG_SIDE";
   if(reason=="" && (side==1 ? (stop>=bid-min_stop || tp<=ask+min_stop)
                             : (stop<=ask+min_stop || tp>=bid-min_stop)))
      reason="STOPS_OUTSIDE_BROKER_DISTANCE";

   ENUM_ORDER_TYPE order_type=side==1?ORDER_TYPE_BUY:ORDER_TYPE_SELL;
   double stop_pnl=0,tp_pnl=0,margin=0,risk=0,net_reward=0,equity=0;
   if(reason=="" && (!OrderCalcProfit(order_type,_Symbol,lots,entry,stop,stop_pnl) || stop_pnl>=0))
      reason="STOP_RISK_CALC_FAILED";
   if(reason=="")
     {
      double cost=2*(ask-bid)*tick_value/tick*lots;
      risk=-stop_pnl+cost;
      equity=AccountInfoDouble(ACCOUNT_EQUITY);
      double per_trade_cap=equity*InpRiskPerTradePct/100.0;
      if(!MathIsValidNumber(risk) || risk<=0) reason="INVALID_RISK_CALC";
      else if(equity<=0 || per_trade_cap<=0) reason="ACCOUNT_EQUITY_INVALID";
      else if(risk>daily_left) reason="DAILY_LOSS_BUDGET";
      else if(risk>per_trade_cap) reason="RISK_OVER_PER_TRADE_CAP";
      else if(!OrderCalcProfit(order_type,_Symbol,lots,entry,tp,tp_pnl) ||
              !MathIsValidNumber(tp_pnl) || tp_pnl<=0) reason="NO_VALID_TP";
      else
        {
         net_reward=tp_pnl-cost;
         if(net_reward<risk) reason="NET_REWARD_TOO_LOW";
        }
     }
   if(reason=="" && (!OrderCalcMargin(order_type,_Symbol,lots,entry,margin) ||
                     margin<=0 || margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)))
      reason="MARGIN_PREFLIGHT_FAILED";
   if(reason=="" && (SymbolInfoInteger(_Symbol,SYMBOL_FILLING_MODE)&SYMBOL_FILLING_FOK)==0)
      reason="FILL_FOK_UNAVAILABLE";

   MqlTradeRequest request={};
   MqlTradeCheckResult check={};
   if(reason=="")
     {
      request.action=TRADE_ACTION_DEAL;
      request.symbol=_Symbol;
      request.type=order_type;
      request.type_filling=ORDER_FILLING_FOK;
      request.volume=lots;
      request.price=entry;
      request.sl=stop;
      request.tp=tp;
      request.deviation=100;
      request.magic=MMSZ_MAGIC;
      request.comment="MMS:ZONEREACT";
      if(!OrderCheck(request,check) || check.retcode!=0) reason="ORDERCHECK_REJECTED";
     }

   if(entry>0 && stop>0 && tp>0 && risk>0)
      g_zr_plan="Entry "+DoubleToString(entry,_Digits)+" · SL "+DoubleToString(stop,_Digits)+
                " · TP "+DoubleToString(tp,_Digits)+" · Risiko "+DoubleToString(risk,2)+" USD";
   string detail="dir="+IntegerToString(side)+" vol="+DoubleToString(lots,2)+
                 " entry="+DoubleToString(entry,_Digits)+
                 " sl="+DoubleToString(stop,_Digits)+
                 " tp="+DoubleToString(tp,_Digits)+
                 " risk="+DoubleToString(risk,4)+" | "+evidence;
   if(reason!="")
     {
      g_order_status="Order OFF · "+reason;
      Print("SniperZoneReactionEA: entry blocked: ",reason," ",detail);
      JournalEvent("BLOCKED",reason+" "+detail);
      return false;
     }

   string detail_full=detail+" reward="+DoubleToString(net_reward,4);
   if(!JournalEvent("PRE_SUBMIT",detail_full))
     {
      g_order_status="Order OFF · JOURNAL_FAILED";
      return false;
     }
   if(GlobalVariableSet(gv,(double)(long)signal_bar)==0)
     {
      g_order_status="Order OFF · DUPLICATE_GUARD_FAILED";
      return false;
     }
   GlobalVariablesFlush();

   g_trade.SetExpertMagicNumber(MMSZ_MAGIC);
   g_trade.SetDeviationInPoints(100);
   g_trade.SetTypeFilling(ORDER_FILLING_FOK);
   bool sent=side==1
             ? g_trade.Buy(lots,_Symbol,0.0,stop,tp,"MMS:ZONEREACT")
             : g_trade.Sell(lots,_Symbol,0.0,stop,tp,"MMS:ZONEREACT");
   uint rc=g_trade.ResultRetcode();
   string desc=g_trade.ResultRetcodeDescription();
   g_order_status=(sent?"ORDER SENT · ":"ORDER FAILED · ")+IntegerToString((long)rc)+" "+desc;
   Print("SniperZoneReactionEA: ",sent?"ENTRY_SENT":"ENTRY_FAILED"," ",detail_full,
         " retcode=",IntegerToString((long)rc)," ",desc);
   JournalEvent(sent?"REQUEST_ACCEPTED":"REQUEST_REJECTED",
                detail_full+" retcode="+IntegerToString((long)rc)+" "+desc);
   if(sent && (rc==TRADE_RETCODE_DONE || rc==TRADE_RETCODE_DONE_PARTIAL))
     {
      ulong order=g_trade.ResultOrder();
      if(order==0 && HistoryDealSelect(g_trade.ResultDeal()))
         order=(ulong)HistoryDealGetInteger(g_trade.ResultDeal(),DEAL_ORDER);
      RecordEntryMetadata(order,risk,equity,evidence);
     }
   return sent;
  }

void DrawReactionZone(const ReactionZone &zone,datetime now,bool confirmed)
  {
   string name=PREFIX+"AREA";
   if(ObjectFind(0,name)<0)
      ObjectCreate(0,name,OBJ_RECTANGLE,0,zone.ready,zone.high,now+300,zone.low);
   else
     {
      ObjectMove(0,name,0,zone.ready,zone.high);
      ObjectMove(0,name,1,now+300,zone.low);
     }
   ObjectSetInteger(0,name,OBJPROP_COLOR,confirmed?clrSeaGreen:zone.side==1?clrDeepSkyBlue:clrDarkOrange);
   ObjectSetInteger(0,name,OBJPROP_STYLE,STYLE_DOT);
   ObjectSetInteger(0,name,OBJPROP_BACK,true);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
  }

void Tile(string key,int y,int height,color fill,color border)
  {
   string name=PREFIX+key;
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_RECTANGLE_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,12);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,382);
   ObjectSetInteger(0,name,OBJPROP_YSIZE,height);
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,fill);
   ObjectSetInteger(0,name,OBJPROP_COLOR,border);
   ObjectSetInteger(0,name,OBJPROP_BORDER_TYPE,BORDER_FLAT);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
  }

void Row(string key,int y,string value,color tint,int size=9)
  {
   string name=PREFIX+key;
   if(StringLen(value)==0) { ObjectDelete(0,name); return; }
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,24);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_COLOR,tint);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,size);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
   ObjectSetString(0,name,OBJPROP_FONT,"Arial");
   ObjectSetString(0,name,OBJPROP_TEXT,value);
  }

struct PendingPreview
  {
   string type, levels, status;
  };

PendingPreview g_limit_preview,g_stop_preview;

void ClearPreview(PendingPreview &plan)
  {
   plan.type="";
   plan.levels="";
   plan.status="";
  }

string PreviewLabel(const PendingPreview &plan)
  {
   return StringLen(plan.type)>0?plan.type+" · "+plan.status:plan.status;
  }

void MakePendingPreview(int side,bool breakout,double rawEntry,double rawStop,
                        const MqlTick &quote,double tick,double distance,PendingPreview &plan)
  {
   plan.type=(side==1?"Buy ":"Sell ")+(breakout?"Stop":"Limit");
   const bool roundUp=breakout?(side==1):(side==-1);
   double entry=NormalizeDouble((roundUp?MathCeil(rawEntry/tick):MathFloor(rawEntry/tick))*tick,_Digits);
   double stop=NormalizeDouble((side==1?MathFloor((rawStop-tick)/tick):
                                MathCeil((rawStop+(quote.ask-quote.bid)+tick)/tick))*tick,_Digits);
   const double risk=side*(entry-stop);
   if(stop<=0 || entry<=0 || risk<distance)
     {
      plan.status="Jarak SL belum layak";
      return;
     }
   double target=entry+side*InpRewardRisk*risk;
   target=NormalizeDouble((side==1?MathFloor(target/tick):MathCeil(target/tick))*tick,_Digits);
   if(target<=0 || side*(target-entry)<distance)
     {
      plan.status="Jarak TP belum layak";
      return;
     }
   plan.levels="Entry "+DoubleToString(entry,_Digits)+" · SL "+DoubleToString(stop,_Digits)+
               " · TP "+DoubleToString(target,_Digits);
   double quotePrice=side==1?quote.ask:quote.bid;
   double fromQuote=(breakout?side:-side)*(entry-quotePrice);
   plan.status=fromQuote<=0?"Harga sudah melewati level":fromQuote<distance?"Terlalu dekat dari quote":
               "Jarak harga valid";
  }

void PreviewPending(const ReactionZone &zone,const MqlRates &trigger,datetime now)
  {
   MqlTick quote={};
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double point=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   if(!SymbolInfoTick(_Symbol,quote) || quote.time<=0 || now<quote.time || now-quote.time>10 ||
      quote.bid<=0 || quote.ask<=quote.bid || tick<=0 || point<=0)
     {
      g_limit_preview.status="Menunggu quote dan spesifikasi broker";
      return;
     }
   int side=zone.side;
   double spread=quote.ask-quote.bid;
   double minDistance=MathMax(tick,SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*point);
   double stop=side==1?MathMin(zone.low,trigger.low):MathMax(zone.high,trigger.high);
   double limitEntry=side==1?zone.high+spread:zone.low;
   double stopEntry=side==1?trigger.high+spread+tick:trigger.low-tick;
   MakePendingPreview(side,false,limitEntry,stop,quote,tick,minDistance,g_limit_preview);
   MakePendingPreview(side,true,stopEntry,stop,quote,tick,minDistance,g_stop_preview);
  }

// The new setup must pass its separate DEMO acceptance before enabling this path.
const bool NECKLINE_EXECUTION_REVIEWED=false;
datetime g_neck_logged=0;
string g_neck_status="",g_neck_reason="",g_neck_levels="";
color g_neck_color=clrDimGray;

void ResetNeckWatch()
  {
   g_neck_status="Menunggu data M15/M1";
   g_neck_reason="Bahu–kepala–bahu dan breakout M15";
   g_neck_levels="";
   g_neck_color=clrDimGray;
   ObjectDelete(0,PREFIX+"NECK_LINE");
   ObjectDelete(0,PREFIX+"NECK_BASE");
  }

void WatchNeckline(const MqlRates &m15[],datetime now,bool originalReady)
  {
   NeckPattern pattern={};
   if(!FindNeckPattern(m15,pattern))
     {
      g_neck_status="Menunggu breakout neckline M15";
      return;
     }
   int side=pattern.base.side;
   string direction=side==1?"BUY":"SELL";
   g_neck_levels="Neck "+DoubleToString(pattern.neckline,_Digits)+" · Base "+
                 DoubleToString(pattern.base.low,_Digits)+"–"+DoubleToString(pattern.base.high,_Digits);
   MqlRates retest[];
   if(!ClosedRates(PERIOD_M1,51,retest) || now<retest[0].time+60 || now-retest[0].time>=120)
      return;
   NeckState state=EvaluateNeckRetest(m15,retest,pattern);
   string status="";
   switch(state)
     {
      case NECK_WAIT:        status="Menunggu breakout neckline M15"; break;
      case NECK_WAIT_RETEST: status="Menunggu retest base"; break;
      case NECK_WAIT_M1:     status="Retest · menunggu reclaim M1"; break;
      case NECK_READY:       status="Kandidat · sweep dan reclaim M1"; break;
      case NECK_INVALID:     status="Batal · M15 tutup melewati base"; break;
      case NECK_EXPIRED:     status="Jendela retest atau konfirmasi habis"; break;
     }
   g_neck_status=direction+" · "+status;
   g_neck_reason=state==NECK_READY?"Break M15 + retest base + reclaim M1":
                                  "Batal: close M15 melewati sisi luar base";
   if(state==NECK_INVALID || state==NECK_EXPIRED)
     { g_neck_color=clrFireBrick; return; }
   g_neck_color=state==NECK_READY?clrSeaGreen:clrDarkViolet;
   string line=PREFIX+"NECK_LINE",box=PREFIX+"NECK_BASE";
   ObjectCreate(0,line,OBJ_TREND,0,pattern.base.ready,pattern.neckline,now+300,pattern.neckline);
   ObjectSetInteger(0,line,OBJPROP_RAY_RIGHT,false);
   ObjectSetInteger(0,line,OBJPROP_COLOR,clrDarkViolet);
   ObjectSetInteger(0,line,OBJPROP_STYLE,STYLE_DASH);
   ObjectSetInteger(0,line,OBJPROP_SELECTABLE,false);
   ObjectSetString(0,line,OBJPROP_TOOLTIP,"Reversal neckline M15 · "+direction);
   ObjectCreate(0,box,OBJ_RECTANGLE,0,pattern.base.ready,pattern.base.high,now+300,pattern.base.low);
   ObjectSetInteger(0,box,OBJPROP_COLOR,g_neck_color);
   ObjectSetInteger(0,box,OBJPROP_STYLE,STYLE_DASHDOT);
   ObjectSetInteger(0,box,OBJPROP_BACK,true);
   ObjectSetInteger(0,box,OBJPROP_SELECTABLE,false);
   ObjectSetString(0,box,OBJPROP_TOOLTIP,g_neck_status+" · "+g_neck_reason);
   if(state!=NECK_READY || pattern.trigger!=retest[0].time+60 || pattern.trigger<=g_neck_logged) return;
   g_neck_logged=pattern.trigger;
   g_neck_candidates++;
   string evidence="NECKLINE "+direction+" | "+g_neck_levels+" | "+g_neck_reason;
   Print("Sniper Zone Reaction research: ",evidence);
   if(NECKLINE_EXECUTION_REVIEWED && !originalReady)
      TryZoneReactionEnter(side,pattern.stop,retest[0].time,evidence);
  }

void PreviewFirstTouch(const ReactionZone &zone,const ReactionZone &zones[],
                       const MqlRates &bar,datetime now)
  {
   g_touch_view=SniperWickContact(zone.side,zone.low,zone.high,zone.ready,bar);
   MqlTick quote={};
   if(!SniperPreviewQuote(now,quote))
     { g_first_reason="Menunggu quote dan chart Bid"; return; }
   const int side=zone.side;
   double near=side==1?zone.high:zone.low;
   double target=0;
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(zones[i].side==side) continue;
      double edge=side==1?zones[i].low:zones[i].high;
      if(side*(edge-near)>0 && (target==0 || side*(edge-target)<0)) target=edge;
     }
   g_first_limit=SniperLimitLevels(side,near,side==1?zone.low:zone.high,target,quote,
                  SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE),
                  SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point,
                  _Symbol=="XAUUSD"?InpMaxSpreadXAU:InpMaxSpreadBTC,g_first_reason);
  }

void ExportReactionAccount(string status,string band)
  {
   RefreshClosedDeals();
   const string path="sniper_zone_reaction_account_"+_Symbol+".csv";
   const string temp=path+".tmp";
   int file=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWrite(file,"sniper-v1",TimeGMT(),AccountInfoString(ACCOUNT_CURRENCY),
             AccountInfoDouble(ACCOUNT_BALANCE),AccountInfoDouble(ACCOUNT_EQUITY),
             AccountInfoDouble(ACCOUNT_PROFIT),"",status,band,g_candidates,
             "","","",g_order_status,g_zr_last_check,
             g_zr_checked>0?TimeToString(g_zr_checked,TIME_DATE|TIME_SECONDS):"",
             g_zr_plan,"","",g_historyAvailable?"ok":"unavailable",
             "","","","",g_quote_view,g_touch_view,g_first_limit,g_first_reason,g_dailyEntryCount,g_dailyPairEntryCount,AutoLabel());
   WriteSniperAccountRows(file);
   FileClose(file);
   FileMove(temp,0,path,FILE_REWRITE);
  }

void PresentReaction(string state,string status,string side="",string band="",
                     string limit="",datetime candle=0)
  {
   const color ink=C'83,55,35', muted=C'117,90,67', border=C'220,193,155';
   const color tone=state=="candidate"?C'28,103,64':state=="waiting_data"?muted:C'137,85,18';
   string checked=candle>0?TimeToString(candle,TIME_DATE|TIME_SECONDS):"";
   string previous=g_last_logged>0?TimeToString(g_last_logged+60,TIME_DATE|TIME_SECONDS):"";
   Tile("CARD",24,558,C'253,247,235',border);
   Tile("HEADER",24,60,C'76,49,32',C'76,49,32');
   Tile("STATE_BAR",84,43,C'245,232,208',border);
   Row("TITLE",32,"Sniper Zone Reaction",C'255,250,238',16);
   Row("MODE",60,_Symbol+"  /  M15 → M1  /  "+AutoLabel(),C'234,202,154',9);
   Row("STATUS",97,status,tone,10);
   Row("ZONE",138,band==""?"Zona M15 · Menunggu zona":"Zona M15 · "+band,ink);
   Row("LIMIT",159,limit==""?"Batas batal · Belum ada zona":"Batas batal M15 · "+limit,muted);
   Row("CHECKED",180,checked==""?"Candle M1 · Menunggu data":"Candle M1 · "+checked,muted);
   Row("LAST_TITLE",209,"KANDIDAT TERAKHIR",muted,8);
   Row("LAST",228,previous==""?"Belum ada kandidat":g_last_side+" · "+previous,ink);
   Row("REFERENCE",248,previous==""?"Batas risiko · Belum tersedia":"Batas risiko · "+g_last_reference,muted);
   Tile("PENDING",269,94,C'245,232,208',border);
   Row("PENDING_TITLE",273,"RENCANA PENDING · PRATINJAU",muted,8);
   string preview=state=="candidate"?PreviewLabel(g_limit_preview):"Menunggu konfirmasi M1";
   Row("PENDING_LIMIT",289,preview,ink,8);
   Row("PENDING_LIMIT_LEVELS",306,state=="candidate"?g_limit_preview.levels:"",muted,8);
   Row("PENDING_STOP",323,state=="candidate"?PreviewLabel(g_stop_preview):"",ink,8);
   Row("PENDING_STOP_LEVELS",340,state=="candidate"?g_stop_preview.levels:"",muted,8);
   Tile("NECK_CARD",369,78,C'248,240,249',border);
   Row("NECK_TITLE",373,"REVERSAL NECKLINE · RISET",muted,8);
   Row("NECK_STATE",389,g_neck_status,g_neck_color,8);
   Row("NECK_REASON",405,g_neck_reason,muted,8);
   Row("NECK_LEVELS",422,g_neck_levels,muted,8);
   Tile("FIRST_LIMIT",454,72,C'248,236,215',border);
   Row("FIRST_QUOTE",458,g_quote_view==""?"Spread · Menunggu quote BID/ASK":g_quote_view,muted,8);
   Row("FIRST_TOUCH",474,g_touch_view,muted,8);
   Row("FIRST_REASON",490,g_first_reason,ink,8);
   Row("FIRST_LEVELS",506,g_first_limit,ink,8);
   RefreshDailyEntries(MMSZ_MAGIC,_Symbol=="BTCUSD"?20261230:20261231);
   Row("ENTRY_COUNT",537,DailyEntriesLabel(),g_dailyEntryCount>0?C'28,103,64':muted);
   Row("ORDER",556,"Order terakhir: "+StringSubstr(g_order_status,0,44),
       StringFind(g_order_status,"ORDER SENT")==0?C'28,103,64':
       (StringFind(g_order_status,"Order OFF")==0 || StringFind(g_order_status,"ORDER FAILED")==0)?C'170,52,44':muted);
   ChartRedraw();

   if(MQLInfoInteger(MQL_TESTER)) return;
   ExportReactionAccount(status,band);
   const string path="sniper_zone_reaction_"+_Symbol+".csv";
   const string temp=path+".tmp";
   int file=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWrite(file,"zone-reaction-v1",_Symbol,state,status,side,band,limit,checked,
             g_last_side,previous,g_last_band,g_last_close,g_last_reference,
             g_limit_preview.type,g_limit_preview.levels,g_limit_preview.status,
             g_stop_preview.type,g_stop_preview.levels,g_stop_preview.status,
             g_neck_status,g_neck_reason,g_neck_levels,g_quote_view,g_touch_view,g_first_limit,g_first_reason,
             g_candidates,g_neck_candidates);
   FileClose(file);
   FileMove(temp,0,path,FILE_REWRITE);
  }

void ScanReaction()
  {
   ResetNeckWatch();
   g_quote_view=""; g_touch_view=""; g_first_limit=""; g_first_reason="";
   MqlTick quote={};
   if(SniperPreviewQuote(TimeTradeServer(),quote)) g_quote_view=SniperQuoteText(quote);
   ClearPreview(g_limit_preview);
   ClearPreview(g_stop_preview);
   MqlRates m15[],m1[];
   datetime now=TimeTradeServer();
   MqlDateTime date={};
   if(now>0 && TimeToStruct(now,date))
     {
      int day=date.year*1000+date.day_of_year;
      if(day!=g_candidate_day)
        {
         g_candidate_day=day;
         g_candidates=0;
         g_neck_candidates=0;
        }
     }
   if(!ClosedRates(PERIOD_M15,M15_COUNT,m15) || !ClosedRates(PERIOD_M1,M1_COUNT,m1) ||
      now<m1[0].time+60 || now-m1[0].time>=120)
     {
      ObjectDelete(0,PREFIX+"AREA");
      PresentReaction("waiting_data","Menunggu candle tertutup M15/M1");
      return;
     }
   ReactionZone zones[];
   MapReactionZones(m15,zones);
   int nearest=-1,confirmed=-1;
   double nearDistance=DBL_MAX, confirmedDistance=DBL_MAX;
   for(int i=0;i<ArraySize(zones);i++)
     {
      double distance=MathMax(0.0,MathMax(zones[i].low-m1[0].close,m1[0].close-zones[i].high));
      bool onCorrectSide=zones[i].side==1?m1[0].close>zones[i].low:m1[0].close<zones[i].high;
      if(onCorrectSide && distance<nearDistance) { nearest=i; nearDistance=distance; }
      if(distance<confirmedDistance && Reaction(zones[i],m1)!="")
        { confirmed=i; confirmedDistance=distance; }
     }
   WatchNeckline(m15,now,confirmed>=0);
   int selected=confirmed>=0?confirmed:nearest;
   if(selected<0)
     {
      ObjectDelete(0,PREFIX+"AREA");
      PresentReaction("waiting_zone","Belum ada zona M15 yang layak", "", "", "", m1[0].time+60);
      return;
     }
   ReactionZone zone=zones[selected];
   bool signal=confirmed>=0;
   string side=zone.side==1?"BUY":"SELL";
   string band=DoubleToString(zone.low,_Digits)+"–"+DoubleToString(zone.high,_Digits);
   DrawReactionZone(zone,now,signal);
   PreviewFirstTouch(zone,zones,m1[0],now);
   if(signal) PreviewPending(zone,m1[0],now);
   string status=signal?"Kandidat "+side+" · Sweep dan reclaim M1":
                        side+" · Menunggu sweep dan reclaim M1";
   if(signal && m1[0].time>g_last_logged)
     {
      g_last_logged=m1[0].time;
      g_candidates++;
      double reference=zone.side==1?MathMin(zone.low,m1[0].low):MathMax(zone.high,m1[0].high);
      g_last_side=side;
      g_last_band=band;
      g_last_close=DoubleToString(m1[0].close,_Digits);
      g_last_reference=DoubleToString(reference,_Digits);
      PrintFormat("Sniper Zone Reaction %s %s | M1 %s | zona M15 %s | close %s | batas risiko %s",
                  _Symbol,side,TimeToString(m1[0].time+60,TIME_DATE|TIME_SECONDS),band,
                  g_last_close,g_last_reference);
      string evidence=_Symbol+" M15 "+band+" | "+Reaction(zone,m1)+" | ref "+g_last_reference+
                      " | close "+g_last_close;
      TryZoneReactionEnter(zone.side,reference,m1[0].time,evidence);
     }
   string limit=(zone.side==1?"Tutup di bawah ":"Tutup di atas ")+
                DoubleToString(zone.side==1?zone.low:zone.high,_Digits);
   PresentReaction(signal?"candidate":"watching",status,side,band,limit,m1[0].time+60);
  }

int OnInit()
  {
   if(_Symbol!="BTCUSD" && _Symbol!="XAUUSD") return INIT_PARAMETERS_INCORRECT;
   if(InpDailyLossLimitUSD<=0 || InpRiskPerTradePct<=0 || InpRiskPerTradePct>100)
      return INIT_PARAMETERS_INCORRECT;
   if(!MathIsValidNumber(InpRewardRisk) || InpRewardRisk<=0)
      return INIT_PARAMETERS_INCORRECT;
   if(!MathIsValidNumber(InpMaxSpreadBTC) || InpMaxSpreadBTC<=0 ||
      !MathIsValidNumber(InpMaxSpreadXAU) || InpMaxSpreadXAU<=0)
      return INIT_PARAMETERS_INCORRECT;
   if(!EventSetTimer(2)) return INIT_FAILED;
   Print("SniperZoneReactionEA auto mode: ",AutoLabel(),
         " daily_loss_limit_usd=",DoubleToString(InpDailyLossLimitUSD,2),
         " risk_per_trade_pct=",DoubleToString(InpRiskPerTradePct,2),
         " reward_risk=",DoubleToString(InpRewardRisk,2));
   ScanReaction();
   return INIT_SUCCEEDED;
  }

void OnTimer() { ScanReaction(); }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   ObjectsDeleteAll(0,PREFIX);
   ChartRedraw();
  }
