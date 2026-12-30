// M5 zones and closed M1 rejection with M15/M30/H1 context.
#property copyright "Multi-Market Desk"
#property version "1.04"
#property strict

#include <Canvas/Canvas.mqh>

input bool InpShowRecentPatterns=true;
input int InpPatternOpacity=10;

const string PREFIX="MM_SNIPER_";
datetime g_last_signal=0;
int g_day=-1, g_candidates=0;
string g_last_setup="—";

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

void Row(string key,int y,string value,color tint,int size=9,int x=27)
  {
   string name=PREFIX+key;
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

void ExportWorkspace()
  {
   if(MQLInfoInteger(MQL_TESTER)) return;
   const string path="sniper_workspace.csv";
   const string temp="sniper_workspace.tmp";
   int file=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWrite(file,"sniper-v1",TimeGMT(),AccountInfoString(ACCOUNT_CURRENCY),
             AccountInfoDouble(ACCOUNT_BALANCE),AccountInfoDouble(ACCOUNT_EQUITY),
             AccountInfoDouble(ACCOUNT_PROFIT),g_trends,g_status,g_setup,g_candidates);
   for(int i=0;i<PositionsTotal();i++)
     {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0) continue;
      FileWrite(file,"position",IntegerToString((long)ticket),PositionGetString(POSITION_SYMBOL),
                EnumToString((ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE)),
                PositionGetDouble(POSITION_VOLUME),PositionGetDouble(POSITION_PRICE_OPEN),
                PositionGetDouble(POSITION_SL),PositionGetDouble(POSITION_TP),
                PositionGetDouble(POSITION_PROFIT)+PositionGetDouble(POSITION_SWAP));
     }
   for(int i=0;i<OrdersTotal();i++)
     {
      ulong ticket=OrderGetTicket(i);
      if(ticket==0) continue;
      FileWrite(file,"pending",IntegerToString((long)ticket),OrderGetString(ORDER_SYMBOL),
                EnumToString((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE)),
                OrderGetDouble(ORDER_VOLUME_CURRENT),OrderGetDouble(ORDER_PRICE_OPEN),
                OrderGetDouble(ORDER_SL),OrderGetDouble(ORDER_TP),"");
     }
   FileClose(file);
   FileMove(temp,0,path,FILE_REWRITE);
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
   Tile("CARD",12,24,396,273,C'252,246,234',C'173,132,86');
   Tile("HEADER",12,24,396,58,C'75,49,31',C'75,49,31');
   Tile("MARKET_TILE",20,90,380,56,C'255,251,243',border);
   Tile("SIGNAL_TILE",20,153,380,69,C'244,230,207',border);
   Tile("ACCOUNT_TILE",20,229,380,60,C'255,251,243',border);

   Row("TITLE",32,"Sniper Scalper",C'255,249,234',16);
   Row("MODE",59,"BTCUSD  /  M5 → M1  /  UJI SINYAL",C'231,199,151');
   Row("MARKET_TITLE",95,"KONTEKS TREN",muted,8);
   string frames[];
   int frameCount=StringSplit(trends,'/',frames);
   for(int i=0;i<4;i++)
     {
      string frame=i<frameCount?frames[i]:" ";
      StringTrimLeft(frame); StringTrimRight(frame);
      color tint=StringFind(frame,"Naik")>=0?green:StringFind(frame,"Turun")>=0?red:muted;
      Row("TF_"+IntegerToString(i),119,frame,tint,9,27+i*91);
     }
   Row("SIGNAL_TITLE",158,"SETUP DAN KONFIRMASI",muted,8);
   Row("STATE",176,status,StringFind(status,"Kandidat")==0?green:
                            StringFind(status,"Tahan")==0?red:C'135,88,15',10);
   Row("SETUP",199,setup,ink);
   Row("ACCOUNT_TITLE",234,"AKUN  /  "+AccountInfoString(ACCOUNT_CURRENCY),muted,8);
   double pnl=AccountInfoDouble(ACCOUNT_PROFIT);
   Row("BALANCE",251,StringFormat("Saldo %.2f",AccountInfoDouble(ACCOUNT_BALANCE)),ink,10);
   Row("PNL",251,StringFormat("P/L berjalan %+.2f",pnl),pnl>0?green:pnl<0?red:muted,10,195);
   Row("COUNT",272,StringFormat("Kandidat hari ini: %d  |  Terakhir: %s",g_candidates,g_last_setup),muted);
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

void Scan()
  {
   ObjectsDeleteAll(0,PREFIX+"ZONE");
   MqlDateTime date={};
   if(TimeToStruct(TimeTradeServer(),date))
     {
      int day=date.year*1000+date.day_of_year;
      if(day!=g_day) { g_day=day; g_candidates=0; g_last_setup="—"; }
     }
   MqlRates m1[],m5[],m15[],m30[],h1[];
   if(!ClosedBars(PERIOD_M1,2,m1) || !ClosedBars(PERIOD_M5,24,m5) ||
      !ClosedBars(PERIOD_M15,6,m15) || !ClosedBars(PERIOD_M30,6,m30) || !ClosedBars(PERIOD_H1,6,h1))
     { Panel("Menunggu data","Candle tertutup belum lengkap","—"); return; }
   int t5=Trend(m5), t15=Trend(m15), t30=Trend(m30), t60=Trend(h1);
   string trends="M5 "+Direction(t5)+" / M15 "+Direction(t15)+" / M30 "+Direction(t30)+" / H1 "+Direction(t60);
   double atr=0;
   for(int i=0;i<14;i++) atr+=m5[i].high-m5[i].low;
   atr/=14;
   MqlTick quote={};
   datetime now=TimeTradeServer();
   if(atr<=0 || !SymbolInfoTick(_Symbol,quote) || quote.bid<=0 || quote.ask<=quote.bid ||
      now<quote.time || now-quote.time>10 || now-m1[0].time>=120)
     { Panel(trends,"Menunggu quote dan candle segar","—"); return; }
   Zone zones[];
   MapZones(m5,atr,zones);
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
      if(nearest>=0) DrawZone(zones[nearest],now);
      Panel(trends,"Menunggu pullback dan respons M1",nearest>=0?zones[nearest].kind+" M5 terdekat":"Belum ada zona aktif");
      return;
     }
   Zone zone=zones[selected];
   DrawZone(zone,now);
   int side=zone.side;
   int opposition=(t15==-side?1:0)+(t30==-side?1:0)+(t60==-side?1:0);
   string context=t5==side?"Continuation":t5==-side?"Reversal":"Transisi";
   string setup=context+" "+(side==1?"BUY":"SELL")+" · "+zone.kind+" · "+pattern;
   if(opposition>=2 || (t60==-side && t5!=side))
     { Panel(trends,"Tahan · konflik timeframe besar",setup); return; }
   if(t5!=side && pattern!="Break struktur M1")
     { Panel(trends,"Tunggu break M1 · konteks M5 belum searah",setup); return; }
   double edge=side==1?zone.high:zone.low;
   double entry=side==1?quote.ask:quote.bid;
   if(side*(quote.bid-edge)<=0 || side*(entry-edge)>0.30*atr || quote.ask-quote.bid>30)
     { Panel(trends,"Tahan · harga atau spread di luar batas",setup); return; }
   double stop=side==1?MathMin(zone.low,m1[0].low):MathMax(zone.high,m1[0].high);
   double room=DBL_MAX;
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(zones[i].side==side || !ZoneActive(zones[i],m5)) continue;
      double target=side==1?zones[i].low:zones[i].high;
      double move=side*(target-entry);
      if(move>0) room=MathMin(room,move);
     }
   double cost=2*(quote.ask-quote.bid);
   if(room==DBL_MAX || room-cost<side*(entry-stop)+cost)
     { Panel(trends,"Tahan · ruang target bersih kurang",setup); return; }
   if(m1[0].time>g_last_signal && (g_last_signal==0 || m1[0].time-g_last_signal>=300))
     {
      g_last_signal=m1[0].time;
      g_candidates++;
      MarkPattern(m1[0],m1[1],side,pattern=="Break struktur M1");
      g_last_setup=(side==1?"BUY ":"SELL ")+zone.kind;
      Print("Sniper candidate: ",setup," entry=",entry," stop_ref=",stop);
     }
   Panel(trends,"Kandidat · uji sinyal",setup);
  }

int OnInit()
  {
   if(_Symbol!="BTCUSD") return INIT_PARAMETERS_INCORRECT;
   if(!EventSetTimer(2)) return INIT_FAILED;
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
