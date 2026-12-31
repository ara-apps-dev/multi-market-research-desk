#property copyright "Multi-Market Desk"
#property version "1.01"
#property description "BTCUSD/XAUUSD research: M15 zones and closed M1 reactions"
#property strict

const string PREFIX="MM_ZONE_REACTION_";
const int M15_COUNT=40;
const int M1_COUNT=8;
datetime g_last_logged=0;
string g_last_side="",g_last_band="",g_last_reference="",g_last_close="";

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
   ObjectSetInteger(0,name,OBJPROP_XSIZE,354);
   ObjectSetInteger(0,name,OBJPROP_YSIZE,height);
   ObjectSetInteger(0,name,OBJPROP_BGCOLOR,fill);
   ObjectSetInteger(0,name,OBJPROP_COLOR,border);
   ObjectSetInteger(0,name,OBJPROP_BORDER_TYPE,BORDER_FLAT);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
  }

void Row(string key,int y,string value,color tint,int size=9)
  {
   string name=PREFIX+key;
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,24);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,y);
   ObjectSetInteger(0,name,OBJPROP_COLOR,tint);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,size);
   ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
   ObjectSetString(0,name,OBJPROP_FONT,"Arial");
   ObjectSetString(0,name,OBJPROP_TEXT,value);
  }

void PresentReaction(string state,string status,string side="",string band="",
                     string limit="",datetime candle=0)
  {
   const color ink=C'83,55,35', muted=C'117,90,67', border=C'220,193,155';
   const color tone=state=="candidate"?C'28,103,64':state=="waiting_data"?muted:C'137,85,18';
   string checked=candle>0?TimeToString(candle,TIME_DATE|TIME_SECONDS):"";
   string previous=g_last_logged>0?TimeToString(g_last_logged+60,TIME_DATE|TIME_SECONDS):"";
   Tile("CARD",24,249,C'253,247,235',border);
   Tile("HEADER",24,60,C'76,49,32',C'76,49,32');
   Tile("STATE_BAR",84,43,C'245,232,208',border);
   Row("TITLE",32,"Sniper Zone Reaction",C'255,250,238',16);
   Row("MODE",60,_Symbol+"  /  M15 → M1  /  RISET",C'234,202,154',9);
   Row("STATUS",97,status,tone,10);
   Row("ZONE",138,band==""?"Zona M15 · Menunggu zona":"Zona M15 · "+band,ink);
   Row("LIMIT",159,limit==""?"Batas batal · Belum ada zona":"Batas batal M15 · "+limit,muted);
   Row("CHECKED",180,checked==""?"Candle M1 · Menunggu data":"Candle M1 · "+checked,muted);
   Row("LAST_TITLE",209,"KANDIDAT TERAKHIR",muted,8);
   Row("LAST",228,previous==""?"Belum ada kandidat":g_last_side+" · "+previous,ink);
   Row("REFERENCE",248,previous==""?"Batas risiko · Belum tersedia":"Batas risiko · "+g_last_reference,muted);
   ChartRedraw();

   if(MQLInfoInteger(MQL_TESTER)) return;
   const string path="sniper_zone_reaction_"+_Symbol+".csv";
   const string temp=path+".tmp";
   int file=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(file==INVALID_HANDLE) return;
   FileWrite(file,"zone-reaction-v1",_Symbol,state,status,side,band,limit,checked,
             g_last_side,previous,g_last_band,g_last_close,g_last_reference);
   FileClose(file);
   FileMove(temp,0,path,FILE_REWRITE);
  }

void ScanReaction()
  {
   MqlRates m15[],m1[];
   datetime now=TimeTradeServer();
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
   string status=signal?"Kandidat "+side+" · Sweep dan reclaim M1":
                        side+" · Menunggu sweep dan reclaim M1";
   if(signal && m1[0].time>g_last_logged)
     {
      g_last_logged=m1[0].time;
      double reference=zone.side==1?MathMin(zone.low,m1[0].low):MathMax(zone.high,m1[0].high);
      g_last_side=side;
      g_last_band=band;
      g_last_close=DoubleToString(m1[0].close,_Digits);
      g_last_reference=DoubleToString(reference,_Digits);
      PrintFormat("Sniper Zone Reaction %s %s | M1 %s | zona M15 %s | close %s | batas risiko %s",
                  _Symbol,side,TimeToString(m1[0].time+60,TIME_DATE|TIME_SECONDS),band,
                  g_last_close,g_last_reference);
     }
   string limit=(zone.side==1?"Tutup di bawah ":"Tutup di atas ")+
                DoubleToString(zone.side==1?zone.low:zone.high,_Digits);
   PresentReaction(signal?"candidate":"watching",status,side,band,limit,m1[0].time+60);
  }

int OnInit()
  {
   if(_Symbol!="BTCUSD" && _Symbol!="XAUUSD") return INIT_PARAMETERS_INCORRECT;
   if(!EventSetTimer(2)) return INIT_FAILED;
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
