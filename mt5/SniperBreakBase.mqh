// Research-only Sniper pattern: confirmed M5 swing break, fresh base, then first M1 retest.
enum BreakBaseState
  {
   BB_WAIT_BREAK, BB_WAIT_BASE, BB_WAIT_RETEST, BB_WAIT_RESPONSE,
   BB_CONFIRMED, BB_INVALID, BB_SWING_RECLAIMED, BB_EXPIRED, BB_MISSED
  };

const int BB_BASE_BARS=4;
const int BB_WINDOW_SECONDS=30*60;
const int BB_M1_BARS=60;

double BreakSwingPrice(const MqlRates &bar,int side)
  {
   return side==-1?bar.low:bar.high;
  }

bool BreakBaseBreak(const MqlRates &m5[],int b,int side,double &level)
  {
   int recent=-1, older=-1;
   // A pivot needs its right-hand candle closed before the break candle opens.
   for(int i=b+2;i<MathMin(b+14,ArraySize(m5)-1);i++)
     {
      double price=BreakSwingPrice(m5[i],side);
      if(side*(price-BreakSwingPrice(m5[i-1],side))<=0 ||
         side*(price-BreakSwingPrice(m5[i+1],side))<=0) continue;
      if(recent<0) recent=i;
      else { older=i; break; }
     }
   if(older<0) return false;
   level=BreakSwingPrice(m5[recent],side);
   double delta=level-BreakSwingPrice(m5[older],side);
   if(side*delta>=0 || side*(m5[b].close-level)<=0 ||
      side*(m5[b+1].close-level)>0) return false;

   double elapsed=(double)(m5[recent].time-m5[older].time);
   if(elapsed<=0) return false;
   double slope=delta/elapsed;
   double line=level+slope*(m5[b].time-m5[recent].time);
   return side*(m5[b].close-line)>0 &&
          side*(m5[b].close-m5[b].open)>=0.6*PriorM5Range(m5,b+1);
  }

BreakBaseState EvaluateBreakBase(const MqlRates &m5[],const MqlRates &m1[],
                                Zone &zone,int &side,double &brokenLevel,datetime &signalTime)
  {
   int breakAt=-1;
   for(int b=0;b<=10;b++)
     {
      if(BreakBaseBreak(m5,b,-1,brokenLevel)) { side=-1; breakAt=b; break; }
      if(BreakBaseBreak(m5,b,1,brokenLevel)) { side=1; breakAt=b; break; }
     }
   if(breakAt<0) return BB_WAIT_BREAK;

   double range=PriorM5Range(m5,breakAt+1);
   for(int i=breakAt-1;i>=0 && breakAt-i<=BB_BASE_BARS;i--)
     {
      if(side*(m5[i].close-brokenLevel)<=0) return BB_SWING_RECLAIMED;
      if(i==breakAt-1) continue;
      const MqlRates base=m5[i+1], impulse=m5[i];
      double edge=side==1?base.high:base.low;
      if(side*(base.close-brokenLevel)<=0 || side*(base.close-base.open)>0 ||
         base.high-base.low>0.8*range || base.high<=base.low) continue;
      if(side*(impulse.close-edge)<0.15*range ||
         side*(impulse.close-impulse.open)<0.8*range) continue;
      zone.side=side;
      zone.low=base.low;
      zone.high=base.high;
      zone.ready=impulse.time+300;
      zone.kind=side==-1?"Supply pasca-break":"Demand pasca-break";
      break;
     }
   if(zone.ready==0) return breakAt<BB_BASE_BARS?BB_WAIT_BASE:BB_EXPIRED;
   if(!ZoneActive(zone,m5)) return BB_INVALID;
   if(m1[0].time+60>=zone.ready+BB_WINDOW_SECONDS) return BB_EXPIRED;

   int touched=-1;
   for(int i=ArraySize(m1)-2;i>=0;i--)
     {
      if(m1[i].time<zone.ready) continue;
      if(touched<0 && m1[i].low<=zone.high && m1[i].high>=zone.low) touched=i;
      if(touched<0) continue;
      if(touched-i>=3) return BB_MISSED;
      if(Response(zone,m1[i],m1[i+1])!="")
        {
         signalTime=m1[i].time+60;
         return BB_CONFIRMED;
        }
     }
   if(touched<0) return BB_WAIT_RETEST;
   return touched>=2?BB_MISSED:BB_WAIT_RESPONSE;
  }

void UpdateBreakBaseWatch(const MqlRates &m5[],bool haveM5,datetime now,
                          string &label,string &levels,color &tint)
  {
   const string name=PREFIX+"BREAK_BASE";
   ObjectDelete(0,name);
   label="Menunggu data M5/M1";
   levels="";
   tint=clrDimGray;
   if(!haveM5) return;

   MqlRates m1[];
   if(!ClosedBars(PERIOD_M1,BB_M1_BARS,m1)) return;
   if(now<m1[0].time+60 || now-m1[0].time>=120)
     {
      label="Menunggu candle M1 segar";
      return;
     }

   Zone zone={};
   int side=0;
   double level=0;
   datetime confirmed=0;
   BreakBaseState state=EvaluateBreakBase(m5,m1,zone,side,level,confirmed);
   string status="";
   switch(state)
     {
      case BB_WAIT_BREAK:      status="Tunggu break swing M5"; break;
      case BB_WAIT_BASE:       status="Tunggu base baru M5"; break;
      case BB_WAIT_RETEST:     status="Tunggu retest pertama"; break;
      case BB_WAIT_RESPONSE:   status="Retest · tunggu respons M1"; break;
      case BB_CONFIRMED:       status="Respons M1 "+TimeToString(confirmed,TIME_MINUTES); break;
      case BB_INVALID:         status="Batal · M5 tembus batas base"; break;
      case BB_SWING_RECLAIMED: status="Batal · M5 kembali melewati swing"; break;
      case BB_EXPIRED:         status="Kedaluwarsa"; break;
      case BB_MISSED:          status="Retest lewat · respons M1 belum lolos"; break;
     }
   label=(side==-1?"SELL · ":side==1?"BUY · ":"")+status;
   bool active=state==BB_WAIT_RETEST || state==BB_WAIT_RESPONSE || state==BB_CONFIRMED;
   tint=state==BB_CONFIRMED?C'34,110,71':
        state==BB_INVALID || state==BB_SWING_RECLAIMED || state==BB_MISSED?C'159,57,48':
        state==BB_WAIT_RESPONSE?C'135,88,15':clrDimGray;
   if(side==0) return;
   levels="Swing "+DoubleToString(level,_Digits);
   if(zone.ready==0) return;
   levels+=" · Base "+DoubleToString(zone.low,_Digits)+"–"+DoubleToString(zone.high,_Digits);
   if(!active) return;
   if(ObjectCreate(0,name,OBJ_RECTANGLE,0,zone.ready,zone.high,now+300,zone.low))
     {
      ObjectSetInteger(0,name,OBJPROP_COLOR,state==BB_CONFIRMED?clrSeaGreen:clrDarkViolet);
      ObjectSetInteger(0,name,OBJPROP_STYLE,STYLE_DOT);
      ObjectSetInteger(0,name,OBJPROP_BACK,true);
      ObjectSetInteger(0,name,OBJPROP_SELECTABLE,false);
      ObjectSetString(0,name,OBJPROP_TOOLTIP,"Riset · "+label+" · "+levels);
     }
  }
