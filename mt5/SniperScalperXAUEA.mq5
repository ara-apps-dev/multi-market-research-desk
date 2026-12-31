// M5 zones and closed M1 rejection with M15/M30/H1 context.
#property copyright "Multi-Market Desk"
#property version "1.11"
#property strict

#include <Canvas/Canvas.mqh>
#include <Trade/Trade.mqh>

input bool   InpShowRecentPatterns=true;
input int    InpPatternOpacity=10;
input double InpMaxSpreadPrice=0.60; // USD price distance, research threshold
input bool   InpAutoTradeEnabled=true;   // auto entry on DEMO only
input bool   InpKillSwitch=false;        // true = block new entries
input double InpDailyLossLimitUSD=10.0;  // hard daily net loss cap
input double InpRiskPerTradePct=10.0;    // per-trade equity risk cap
input long   InpAllowedDemoLogin=107098587; // verified FBS-Demo allowlist
input string InpAllowedDemoServer="FBS-Demo";

const string PREFIX="MM_SNIPER_XAU_";
const long MMS_MAGIC=20261231;
datetime g_last_signal=0;
int g_day=-1, g_candidates=0;
string g_last_setup="Belum ada";
string g_order_status="Belum ada pemeriksaan";
CTrade g_trade;

struct PatternMark
  {
   datetime start,end;
   double low,high;
   int side;
  };

PatternMark g_marks[3];
CCanvas g_mark_canvas[3];

void DrawPatternMarks()
  {
   for(int i=0;i<3;i++)
     {
      g_mark_canvas[i].Destroy();
      string name=PREFIX+"MARK_"+IntegerToString(i);
      ObjectDelete(0,name+"_label");
      if(!InpShowRecentPatterns || _Period!=PERIOD_M1 || g_marks[i].start<=0) continue;
      int x1,y1,x2,y2;
      if(!ChartTimePriceToXY(0,0,g_marks[i].start,g_marks[i].high,x1,y1) ||
         !ChartTimePriceToXY(0,0,g_marks[i].end,g_marks[i].low,x2,y2)) continue;
      x1=MathMax(0,x1); y1=MathMax(0,y1);
      x2=MathMin(x2,(int)ChartGetInteger(0,CHART_WIDTH_IN_PIXELS)-1);
      y2=MathMin(y2,(int)ChartGetInteger(0,CHART_HEIGHT_IN_PIXELS,0)-1);
      if(x2<=x1 || y2<=y1) continue;
      bool buy=g_marks[i].side==1;
      color tint=buy?clrMediumSeaGreen:clrLightCoral;
      if(g_mark_canvas[i].CreateBitmapLabel(name,x1,y1,x2-x1,y2-y1,COLOR_FORMAT_ARGB_NORMALIZE))
        {
         ObjectSetInteger(0,name,OBJPROP_BACK,true);
         ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
         ObjectSetString(0,name,OBJPROP_TOOLTIP,"\n");
         int alpha=(int)MathMax(0,MathMin(100,InpPatternOpacity))*255/100;
         if(i>0) alpha=alpha*2/3;
         g_mark_canvas[i].Erase(ColorToARGB(tint,(uchar)alpha));
         g_mark_canvas[i].Update(false);
        }
      string label=name+"_label";
      if(ObjectCreate(0,label,OBJ_TEXT,0,g_marks[i].end,g_marks[i].high))
        {
         ObjectSetInteger(0,label,OBJPROP_ANCHOR,ANCHOR_RIGHT_LOWER);
         ObjectSetInteger(0,label,OBJPROP_COLOR,tint);
         ObjectSetInteger(0,label,OBJPROP_FONTSIZE,8);
         ObjectSetInteger(0,label,OBJPROP_SELECTABLE,false);
         ObjectSetString(0,label,OBJPROP_TEXT,buy?"BUY":"SELL");
         ObjectSetString(0,label,OBJPROP_TOOLTIP,"Kandidat Sniper M1 · uji sinyal");
        }
     }
   ChartRedraw();
  }

void MarkPattern(const MqlRates &last,const MqlRates &previous,int side,bool includePrevious)
  {
   if(!InpShowRecentPatterns) return;
   for(int i=2;i>0;i--) g_marks[i]=g_marks[i-1];
   g_marks[0].start=includePrevious?previous.time:last.time;
   g_marks[0].end=last.time+60;
   g_marks[0].low=includePrevious?MathMin(last.low,previous.low):last.low;
   g_marks[0].high=includePrevious?MathMax(last.high,previous.high):last.high;
   g_marks[0].side=side;
   DrawPatternMarks();
  }

struct Zone
  {
   int side;
   double low,high;
   datetime ready;
   string kind;
  };

bool ClosedBars(ENUM_TIMEFRAMES tf,int count,MqlRates &bars[])
  {
   ArraySetAsSeries(bars,true);
   if(CopyRates(_Symbol,tf,1,count,bars)!=count) return false;
   int seconds=PeriodSeconds(tf);
   if(bars[0].time+seconds!=iTime(_Symbol,tf,0)) return false;
   for(int i=1;i<count;i++)
      if(bars[i-1].time-bars[i].time!=seconds) return false;
   return true;
  }

int Trend(const MqlRates &bars[])
  {
   double high=bars[0].high, low=bars[0].low, oldHigh=bars[3].high, oldLow=bars[3].low;
   for(int i=1;i<3;i++)
     {
      high=MathMax(high,bars[i].high); low=MathMin(low,bars[i].low);
      oldHigh=MathMax(oldHigh,bars[i+3].high); oldLow=MathMin(oldLow,bars[i+3].low);
     }
   return high>oldHigh && low>oldLow?1:high<oldHigh && low<oldLow?-1:0;
  }

string Direction(int side)
  {
   return side==1?"Naik":side==-1?"Turun":"Netral";
  }

void AddZone(Zone &zones[],int side,double low,double high,datetime ready,string kind)
  {
   int n=ArraySize(zones);
   ArrayResize(zones,n+1);
   zones[n].side=side; zones[n].low=low; zones[n].high=high;
   zones[n].ready=ready; zones[n].kind=kind;
  }

void MapZones(const MqlRates &m5[],double atr,Zone &zones[])
  {
   const double half=0.12*atr;
   for(int i=2;i<22;i++)
     {
      if(m5[i].low<m5[i-1].low && m5[i].low<m5[i+1].low &&
         MathMax(m5[i-1].close,m5[i-2].close)-m5[i].low>=0.8*atr)
         AddZone(zones,1,m5[i].low-half,m5[i].low+half,m5[i-2].time+300,"Support");
      if(m5[i].high>m5[i-1].high && m5[i].high>m5[i+1].high &&
         m5[i].high-MathMin(m5[i-1].close,m5[i-2].close)>=0.8*atr)
         AddZone(zones,-1,m5[i].high-half,m5[i].high+half,m5[i-2].time+300,"Resistance");
      if(m5[i-2].low-m5[i].high>=0.15*atr && m5[i-1].close-m5[i-1].open>=0.6*atr)
         AddZone(zones,1,m5[i].high,m5[i-2].low,m5[i-2].time+300,"Gap naik");
      if(m5[i].low-m5[i-2].high>=0.15*atr && m5[i-1].open-m5[i-1].close>=0.6*atr)
         AddZone(zones,-1,m5[i-2].high,m5[i].low,m5[i-2].time+300,"Gap turun");
     }
  }

bool ZoneActive(const Zone &zone,const MqlRates &m5[])
  {
   double edge=zone.side==1?zone.low:zone.high;
   for(int i=0;i<ArraySize(m5) && m5[i].time>=zone.ready;i++)
      if(zone.side*(m5[i].close-edge)<=0) return false;
   return true;
  }

string Response(const Zone &zone,const MqlRates &last,const MqlRates &previous)
  {
   int side=zone.side;
   double edge=side==1?zone.high:zone.low;
   double span=last.high-last.low;
   if(last.time<zone.ready || span<=0 || side*(last.close-edge)<=0) return "";
   bool touched=last.low<=zone.high && last.high>=zone.low;
   bool prior_touch=previous.time>=zone.ready && previous.low<=zone.high && previous.high>=zone.low;
   double wick=side==1?MathMin(last.open,last.close)-last.low:last.high-MathMax(last.open,last.close);
   if(touched && wick>=0.35*span && side*(last.close-last.open)>0) return "Penolakan wick";
   if((touched || prior_touch) && side*(last.close-last.open)>=0.45*span &&
      side*(last.close-(side==1?previous.high:previous.low))>0) return "Break struktur M1";
   return "";
  }

#include "SniperWorkspace.mqh"
#include "SniperLimitPreview.mqh"
#include "SniperBreakBase.mqh"
#include "SniperContinuation.mqh"

void Row(string key,int y,string value,color tint,int size=9,int x=27)
  {
   string name=PREFIX+key;
   if(value=="")
     {
      ObjectDelete(0,name);
      return;
     }
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,size);
   ObjectSetInteger(0,name,OBJPROP_COLOR,tint);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
   ObjectSetString(0,name,OBJPROP_FONT,"Arial");
   ObjectSetString(0,name,OBJPROP_TEXT,value);
  }

string g_trends="",g_status="",g_setup="";
string g_zone_reason="",g_trigger_reason="",g_filter_reason="";
string g_flip_watch="",g_base_watch="",g_break_watch="Menunggu data M5/M1";
string g_break_zone="";
string g_quote_view="",g_touch_view="",g_limit_view="",g_limit_reason="";
color g_break_color=clrDimGray;
string g_continuation_watch="",g_continuation_levels="";
color g_continuation_color=clrDimGray;
string g_last_check="",g_last_plan="";
datetime g_last_check_time=0;

void ExportWorkspace()
  {
   if(MQLInfoInteger(MQL_TESTER)) return;
   const string path="sniper_xau_workspace.csv";
   const string temp="sniper_xau_workspace.tmp";
   RefreshClosedDeals();
   int file=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWrite(file,"sniper-v1",TimeGMT(),AccountInfoString(ACCOUNT_CURRENCY),
             AccountInfoDouble(ACCOUNT_BALANCE),AccountInfoDouble(ACCOUNT_EQUITY),
             AccountInfoDouble(ACCOUNT_PROFIT),g_trends,g_status,g_setup,g_candidates,
             g_zone_reason,g_trigger_reason,g_filter_reason,g_order_status,g_last_check,
             g_last_check_time>0?TimeToString(g_last_check_time,TIME_DATE|TIME_SECONDS):"",
             g_last_plan,g_flip_watch,g_base_watch,g_historyAvailable?"ok":"unavailable",g_break_watch,g_break_zone,
             g_continuation_watch,g_continuation_levels,g_quote_view,g_touch_view,g_limit_view,g_limit_reason,g_dailyEntryCount,g_dailyPairEntryCount,AutoLabel());
   WriteSniperAccountRows(file);
   FileClose(file);
   FileMove(temp,0,path,FILE_REWRITE);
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
   string file="sniper_xau_events.csv";
   int handle=FileOpen(file,FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_SHARE_READ,',');
   if(handle==INVALID_HANDLE)
      handle=FileOpen(file,FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(handle==INVALID_HANDLE)
     {
      Print("SniperScalperXAUEA: journal open failed, error ",GetLastError());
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

bool TrySniperEnter(int side,double stop_raw,double target,datetime signal_bar)
  {
   g_last_check=g_setup+" | "+g_trends+" | "+g_zone_reason+" | "+g_trigger_reason;
   g_last_check_time=TimeGMT();
   g_last_plan="";
   string reason="";
   if(signal_bar<=0) reason="INVALID_SIGNAL_BAR";
   else if(!InpAutoTradeEnabled) reason="AUTO_OFF";
   else if(InpKillSwitch) reason="KILL_SWITCH";
   else if(!IsDemoAccount()) reason="ACCOUNT_NOT_DEMO";
   else if(InpAllowedDemoLogin<=0 ||
           AccountInfoInteger(ACCOUNT_LOGIN)!=InpAllowedDemoLogin) reason="ACCOUNT_LOGIN_NOT_ALLOWLISTED";
   else if(AccountInfoString(ACCOUNT_SERVER)!=InpAllowedDemoServer) reason="SERVER_MISMATCH";
   else if(AccountInfoString(ACCOUNT_CURRENCY)!="USD") reason="ACCOUNT_CURRENCY_NOT_USD";
   else if(_Symbol!="XAUUSD") reason="SYMBOL_NOT_ALLOWLISTED";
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
   if(reason=="" && (bid<=0 || ask<=bid || point<=0 || tick<=0 || tick_value<=0))
      reason="INVALID_QUOTE_OR_SPEC";
   if(reason=="" && ask-bid>InpMaxSpreadPrice) reason="SPREAD_TOO_WIDE";
   if(reason=="" && (vmin<=0 || vmax<=0 || vstep<=0)) reason="INVALID_VOLUME_SPEC";
   double lots=vmin;
   if(reason=="" && (lots<vmin || lots>vmax ||
                     MathAbs(lots/vstep-MathRound(lots/vstep))>1e-6)) reason="VOLUME_OUTSIDE_BROKER_LIMITS";

   double entry=side==1?ask:bid;
   double stop=stop_raw, tp=target;
   if(reason=="")
     {
      double spread=ask-bid;
      if(side==1)
        {
         stop=MathFloor(stop/tick)*tick;
         tp=MathFloor(tp/tick)*tick;
        }
      else
        {
         stop=MathCeil((stop+spread+tick)/tick)*tick;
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
      request.magic=MMS_MAGIC;
      request.comment="MMS:SNIPERXAU";
      if(!OrderCheck(request,check) || check.retcode!=0) reason="ORDERCHECK_REJECTED";
     }

   if(entry>0 && stop>0 && tp>0)
     {
      g_last_plan=StringFormat("Entry %s · SL %s · TP %s · spread %s",
                   DoubleToString(entry,_Digits),DoubleToString(stop,_Digits),
                   DoubleToString(tp,_Digits),DoubleToString(ask-bid,_Digits));
      if(risk>0 && MathIsValidNumber(risk))
         g_last_plan+=StringFormat(" · Risiko %.2f USD",risk);
      if(tp_pnl>0 && risk>0 && MathIsValidNumber(net_reward/risk))
         g_last_plan+=StringFormat(" · R:R net %.2f",net_reward/risk);
     }
   string detail="dir="+IntegerToString(side)+" vol="+DoubleToString(lots,2)+
                 " entry="+DoubleToString(entry,_Digits)+
                 " sl="+DoubleToString(stop,_Digits)+
                 " tp="+DoubleToString(tp,_Digits)+
                 " risk="+DoubleToString(risk,4)+" | "+g_last_check;
   if(reason!="")
     {
      g_order_status="Order OFF · "+reason;
      Print("SniperScalperXAUEA: entry blocked: ",reason," ",detail);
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

   g_trade.SetExpertMagicNumber(MMS_MAGIC);
   g_trade.SetDeviationInPoints(100);
   g_trade.SetTypeFilling(ORDER_FILLING_FOK);
   bool sent=side==1
             ? g_trade.Buy(lots,_Symbol,0.0,stop,tp,"MMS:SNIPERXAU")
             : g_trade.Sell(lots,_Symbol,0.0,stop,tp,"MMS:SNIPERXAU");
   uint rc=g_trade.ResultRetcode();
   string desc=g_trade.ResultRetcodeDescription();
   g_order_status=(sent?"ORDER SENT · ":"ORDER FAILED · ")+IntegerToString((long)rc)+" "+desc;
   Print("SniperScalperXAUEA: ",sent?"ENTRY_SENT":"ENTRY_FAILED"," ",detail_full,
         " retcode=",IntegerToString((long)rc)," ",desc);
   JournalEvent(sent?"REQUEST_ACCEPTED":"REQUEST_REJECTED",
                detail_full+" retcode="+IntegerToString((long)rc)+" "+desc);
   if(sent && (rc==TRADE_RETCODE_DONE || rc==TRADE_RETCODE_DONE_PARTIAL))
     {
      ulong order=g_trade.ResultOrder();
      if(order==0 && HistoryDealSelect(g_trade.ResultDeal()))
         order=(ulong)HistoryDealGetInteger(g_trade.ResultDeal(),DEAL_ORDER);
      RecordEntryMetadata(order,risk,equity,g_last_check+" | "+g_filter_reason);
     }
   return sent;
  }

void Tile(string key,int x,int y,int width,int height,color fill,color border)
  {
   string name=PREFIX+key;
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_RECTANGLE_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,x);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_XSIZE,width);
   ObjectSetInteger(0,name,OBJPROP_YSIZE,height);
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,fill);
   ObjectSetInteger(0,name,OBJPROP_COLOR,border);
   ObjectSetInteger(0,name,OBJPROP_BORDER_TYPE,BORDER_FLAT);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
  }

void Panel(string trends,string status,string setup)
  {
   g_trends=trends; g_status=status; g_setup=setup;
   const color ink=C'78,54,34', muted=C'111,88,67', border=C'232,213,184';
   const color green=C'34,110,71', red=C'159,57,48';
   Tile("CARD",12,24,396,613,C'252,246,234',C'173,132,86');
   Tile("HEADER",12,24,396,58,C'75,49,31',C'75,49,31');
   Tile("MARKET_TILE",20,90,380,56,C'255,251,243',border);
   Tile("SIGNAL_TILE",20,153,380,69,C'244,230,207',border);
   Tile("ACCOUNT_TILE",20,229,380,60,C'255,251,243',border);
   Tile("EVIDENCE_TILE",20,296,380,78,C'255,251,243',border);

   Row("TITLE",32,"Sniper Scalper · XAUUSD",C'255,249,234',16);
   Row("MODE",59,"M5 → M1  /  "+AutoLabel(),C'231,199,151');
   Row("MARKET_TITLE",95,"KONTEKS TREN",muted,8);
   string frames[];
   int frameCount=StringSplit(trends,'/',frames);
   string timeframes[4]={"M5","M15","M30","H1"};
   for(int i=0;i<4;i++)
     {
      string frame=i<frameCount?frames[i]:timeframes[i]+" Menunggu data";
      StringTrimLeft(frame); StringTrimRight(frame);
      color tint=StringFind(frame,"Naik")>=0?green:StringFind(frame,"Turun")>=0?red:muted;
      Row("TF_"+IntegerToString(i),110+(i/2)*17,frame,tint,9,27+(i%2)*183);
     }
   Row("SIGNAL_TITLE",158,"SETUP DAN KONFIRMASI",muted,8);
   Row("STATE",176,status,StringFind(status,"Kandidat")==0?green:
                            StringFind(status,"Tahan")==0?red:C'135,88,15',10);
   Row("SETUP",199,setup,ink);
   string currency=AccountInfoString(ACCOUNT_CURRENCY);
   bool haveAccount=AccountInfoInteger(ACCOUNT_LOGIN)>0 && currency!="";
   Row("ACCOUNT_TITLE",234,haveAccount?"AKUN  /  "+currency:"AKUN MT5",muted,8);
   double pnl=AccountInfoDouble(ACCOUNT_PROFIT);
   Row("BALANCE",251,haveAccount?StringFormat("Saldo %.2f",AccountInfoDouble(ACCOUNT_BALANCE)):
                                "Menunggu data akun",haveAccount?ink:muted,10);
   Row("PNL",251,haveAccount?StringFormat("P/L berjalan %+.2f",pnl):"",
       pnl>0?green:pnl<0?red:muted,10,195);
   Row("COUNT",272,StringFormat("Kandidat hari ini: %d  |  Terakhir: %s",g_candidates,g_last_setup),muted);
   Row("REASON_TITLE",301,"BUKTI KEPUTUSAN",muted,8);
   Row("REASON_ZONE",320,g_zone_reason==""?"Zona: Belum dinilai":g_zone_reason,muted);
   Row("REASON_TRIGGER",338,g_trigger_reason==""?"Pemicu M1: Belum dinilai":g_trigger_reason,muted);
   Row("REASON_FILTER",357,g_filter_reason==""?"Pemeriksaan: Menunggu evaluasi":g_filter_reason,
       StringFind(status,"Tahan")==0?red:StringFind(status,"Kandidat")==0?green:muted);
   Tile("WATCH_TILE",20,381,380,131,C'255,251,243',border);
   Row("WATCH_TITLE",385,"PANTAUAN RISET M5  /  S/R FLIP & SUPPLY DEMAND",muted,8);
   Row("WATCH_FLIP",402,g_flip_watch==""?"S/R Flip · Menunggu data":"S/R Flip · "+g_flip_watch,ink,8);
   Row("WATCH_BASE",419,g_base_watch==""?"S&D · Menunggu data":"S&D · "+g_base_watch,ink,8);
   Row("WATCH_BREAK",436,"Break-base · "+g_break_watch,g_break_color,8);
   Row("WATCH_LEVEL",453,g_break_zone,muted,8);
   Row("WATCH_CONTINUATION",472,"Continuation · "+g_continuation_watch,g_continuation_color,8);
   Row("WATCH_CONTINUATION_LEVELS",489,g_continuation_levels,muted,8);
   Tile("LIMIT_TILE",20,519,380,73,C'244,230,207',border);
   Row("QUOTE_VIEW",524,g_quote_view==""?"Spread · Menunggu quote BID/ASK":g_quote_view,muted,8);
   Row("LIMIT_TOUCH",540,g_touch_view,muted,8);
   Row("LIMIT_REASON",556,g_limit_reason,ink,8);
   Row("LIMIT_VIEW",572,g_limit_view,ink,8);
   RefreshDailyEntries(MMS_MAGIC,20261232);
   Row("ENTRY_COUNT",599,DailyEntriesLabel(),g_dailyEntryCount>0?green:muted);
   Row("ORDER",618,"Order terakhir: "+StringSubstr(g_order_status,0,44),
       StringFind(g_order_status,"ORDER SENT")==0?green:
       (StringFind(g_order_status,"Order OFF")==0 || StringFind(g_order_status,"ORDER FAILED")==0)?red:muted);
   ChartRedraw();
  }

void DrawZone(const Zone &zone,datetime now)
  {
   string name=PREFIX+"ZONE";
   if(ObjectCreate(0,name,OBJ_RECTANGLE,0,zone.ready,zone.high,now+300,zone.low))
     {
      ObjectSetInteger(0,name,OBJPROP_COLOR,zone.side==1?clrDeepSkyBlue:clrDarkOrange);
      ObjectSetInteger(0,name,OBJPROP_BACK,true);
      ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
      ObjectSetString(0,name,OBJPROP_TOOLTIP,zone.kind+" M5 · "+DoubleToString(zone.low,_Digits)+"–"+DoubleToString(zone.high,_Digits));
     }
  }

void PreviewZoneLimit(const Zone &zone,const Zone &zones[],const MqlRates &m5[],
                      const MqlRates &bar,const MqlTick &quote)
  {
   const int side=zone.side;
   const double near=side==1?zone.high:zone.low;
   double target=0;
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(zones[i].side==side || !ZoneActive(zones[i],m5)) continue;
      double edge=side==1?zones[i].low:zones[i].high;
      if(side*(edge-near)>0 && (target==0 || side*(edge-target)<0)) target=edge;
     }
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double distance=SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point;
   g_touch_view=SniperWickContact(side,zone.low,zone.high,zone.ready,bar);
   if(SymbolInfoInteger(_Symbol,SYMBOL_CHART_MODE)!=SYMBOL_CHART_MODE_BID)
     { g_limit_reason="Butuh struktur candle Bid"; return; }
   g_limit_view=SniperLimitLevels(side,near,side==1?zone.low:zone.high,target,quote,tick,distance,
                                  InpMaxSpreadPrice,g_limit_reason);
  }

void Scan()
  {
   g_zone_reason=""; g_trigger_reason=""; g_filter_reason="";
   g_quote_view=""; g_touch_view=""; g_limit_view=""; g_limit_reason="";
   g_flip_watch=""; g_base_watch="";
   ObjectsDeleteAll(0,PREFIX+"ZONE");
   MqlDateTime date={};
   if(TimeToStruct(TimeTradeServer(),date))
     {
      int day=date.year*1000+date.day_of_year;
      if(day!=g_day) { g_day=day; g_candidates=0; g_last_setup="Belum ada"; }
     }
   MqlRates m1[],m5[],m5Trend[],m15[],m30[],h1[];
   bool haveM5=ClosedBars(PERIOD_M5,24,m5);
   bool haveM5Trend=haveM5 || ClosedBars(PERIOD_M5,6,m5Trend);
   bool haveM1=ClosedBars(PERIOD_M1,2,m1);
   bool haveM15=ClosedBars(PERIOD_M15,6,m15);
   bool haveM30=ClosedBars(PERIOD_M30,6,m30);
   bool haveH1=ClosedBars(PERIOD_H1,6,h1);
   int t5=haveM5?Trend(m5):haveM5Trend?Trend(m5Trend):0;
   int t15=haveM15?Trend(m15):0, t30=haveM30?Trend(m30):0, t60=haveH1?Trend(h1):0;
   string trends="M5 "+(haveM5Trend?Direction(t5):"Menunggu data")+
                 " / M15 "+(haveM15?Direction(t15):"Menunggu data")+
                 " / M30 "+(haveM30?Direction(t30):"Menunggu data")+
                 " / H1 "+(haveH1?Direction(t60):"Menunggu data");
   datetime scanTime=TimeTradeServer();
   UpdateBreakBaseWatch(m5,haveM5,scanTime,g_break_watch,g_break_zone,g_break_color);
   UpdateContinuationWatch(m5,haveM5,scanTime,g_continuation_watch,g_continuation_levels,g_continuation_color);
   if(!haveM1 || !haveM5 || !haveM15 || !haveM30 || !haveH1)
     {
      string missing=(haveM1?"":" M1")+(haveM5?"":" M5")+(haveM15?"":" M15")+
                     (haveM30?"":" M30")+(haveH1?"":" H1");
      Panel(trends,"Candle tertutup belum lengkap","Menunggu:"+missing);
      return;
     }
   double atr=0;
   for(int i=0;i<14;i++) atr+=m5[i].high-m5[i].low;
   atr/=14;
   MqlTick quote={};
   datetime now=TimeTradeServer();
   if(atr<=0 || !SymbolInfoTick(_Symbol,quote) || quote.bid<=0 || quote.ask<=quote.bid ||
      now<quote.time || now-quote.time>10 || now-m1[0].time>=120)
     { Panel(trends,"Menunggu quote dan candle segar","Setup belum dinilai"); return; }
   g_quote_view=SniperQuoteText(quote);
   Zone zones[];
   MapZones(m5,atr,zones);
   Zone flips[],bases[];
   MapWatchZones(m5,zones,flips,bases);
   g_flip_watch=WatchSummary(flips,m5,m1,quote.bid);
   g_base_watch=WatchSummary(bases,m5,m1,quote.bid);
   int selected=-1, nearest=-1;
   double distance=DBL_MAX, nearDistance=DBL_MAX;
   string pattern="";
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(!ZoneActive(zones[i],m5)) continue;
      double gap=MathAbs(quote.bid-(zones[i].high+zones[i].low)*0.5);
      if(gap<nearDistance) { nearest=i; nearDistance=gap; }
      string signal=Response(zones[i],m1[0],m1[1]);
      if(signal!="" && gap<distance) { selected=i; distance=gap; pattern=signal; }
     }
   if(selected<0)
     {
      if(nearest>=0)
        {
         DrawZone(zones[nearest],now);
         PreviewZoneLimit(zones[nearest],zones,m5,m1[0],quote);
         g_zone_reason="Pantau: "+zones[nearest].kind+" M5";
        }
      g_trigger_reason="Pemicu M1 belum terkonfirmasi";
      Panel(trends,"Menunggu pullback dan respons M1",nearest>=0?zones[nearest].kind+" M5 terdekat":"Belum ada zona aktif");
      return;
     }
   Zone zone=zones[selected];
   DrawZone(zone,now);
   PreviewZoneLimit(zone,zones,m5,m1[0],quote);
   int side=zone.side;
   int opposition=(t15==-side?1:0)+(t30==-side?1:0)+(t60==-side?1:0);
   string context=t5==side?"Continuation":t5==-side?"Reversal":"Transisi";
   string setup=context+" "+(side==1?"BUY":"SELL")+" · "+zone.kind+" · "+pattern;
   g_zone_reason=StringFormat("%s M5 · %s–%s",zone.kind,DoubleToString(zone.low,_Digits),DoubleToString(zone.high,_Digits));
   g_trigger_reason="M1: "+pattern+" · "+context;
   string opposing=(t15==-side?"M15 ":"")+(t30==-side?"M30 ":"")+(t60==-side?"H1":"");
   if(opposition>=2 || (t60==-side && t5!=side))
     {
      g_filter_reason="Melawan arah "+(side==1?"BUY: ":"SELL: ")+opposing;
      Panel(trends,"Tahan · konflik timeframe besar",setup); return;
     }
   if(t5!=side && pattern!="Break struktur M1")
     { g_filter_reason="M5 belum searah · perlu break M1"; Panel(trends,"Tunggu break M1 · konteks M5 belum searah",setup); return; }
   double edge=side==1?zone.high:zone.low;
   double entry=side==1?quote.ask:quote.bid;
   if(side*(quote.bid-edge)<=0 || side*(entry-edge)>0.30*atr || quote.ask-quote.bid>InpMaxSpreadPrice)
     {
      g_filter_reason=quote.ask-quote.bid>InpMaxSpreadPrice?"Spread melewati batas":
                      side*(quote.bid-edge)<=0?"Harga kembali ke zona":"Harga sudah terlalu jauh dari zona";
      Panel(trends,"Tahan · harga atau spread di luar batas",setup); return;
     }
   double stop=side==1?MathMin(zone.low,m1[0].low):MathMax(zone.high,m1[0].high);
   double room=DBL_MAX, target=0;
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(zones[i].side==side || !ZoneActive(zones[i],m5)) continue;
      double zone_target=side==1?zones[i].low:zones[i].high;
      double move=side*(zone_target-entry);
      if(move>0 && move<room) { room=move; target=zone_target; }
     }
   double cost=2*(quote.ask-quote.bid);
   if(room==DBL_MAX || room-cost<side*(entry-stop)+cost)
     {
      g_filter_reason=room==DBL_MAX?"Zona lawan belum ditemukan":"Ruang target kurang setelah estimasi biaya";
      Panel(trends,"Tahan · ruang target bersih kurang",setup); return;
     }
   g_filter_reason="Filter tren, spread dan ruang target lolos";
   if(m1[0].time>g_last_signal && (g_last_signal==0 || m1[0].time-g_last_signal>=300))
     {
      g_last_signal=m1[0].time;
      g_candidates++;
      MarkPattern(m1[0],m1[1],side,pattern=="Break struktur M1");
      g_last_setup=(side==1?"BUY ":"SELL ")+zone.kind;
      Print("Sniper candidate: ",setup," entry=",entry," stop_ref=",stop," tp_ref=",target);
      g_setup=setup; g_trends=trends;
      TrySniperEnter(side,stop,target,m1[0].time);
     }
   Panel(trends,"Kandidat · filter setup lolos",setup);
  }

int OnInit()
  {
   if(_Symbol!="XAUUSD") return INIT_PARAMETERS_INCORRECT;
   if(!MathIsValidNumber(InpMaxSpreadPrice) || InpMaxSpreadPrice<=0)
      return INIT_PARAMETERS_INCORRECT;
   if(InpDailyLossLimitUSD<=0 || InpRiskPerTradePct<=0 || InpRiskPerTradePct>100)
      return INIT_PARAMETERS_INCORRECT;
   if(!EventSetTimer(2)) return INIT_FAILED;
   Print("SniperScalperXAUEA auto mode: ",AutoLabel(),
         " daily_loss_limit_usd=",DoubleToString(InpDailyLossLimitUSD,2),
         " risk_per_trade_pct=",DoubleToString(InpRiskPerTradePct,2));
   Scan();
   ExportWorkspace();
   if(g_marks[0].start>0) DrawPatternMarks();
   return INIT_SUCCEEDED;
  }

void OnTimer() { Scan(); ExportWorkspace(); }
void OnChartEvent(const int id,const long &lparam,const double &dparam,const string &sparam)
  {
   if(id==CHARTEVENT_CHART_CHANGE && g_marks[0].start>0) DrawPatternMarks();
  }
void OnDeinit(const int reason)
  {
   EventKillTimer();
   for(int i=0;i<3;i++) g_mark_canvas[i].Destroy();
   ObjectsDeleteAll(0,PREFIX);
   ChartRedraw();
  }
