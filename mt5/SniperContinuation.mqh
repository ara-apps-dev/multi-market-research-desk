// Research-only continuation after an M5 range break.
enum ContinuationState
  {
   CT_WAIT_BREAK, CT_WAIT_PULLBACK, CT_WAIT_TRIGGER, CT_CONFIRMED,
   CT_FAILED, CT_EXTENDED, CT_EXPIRED
  };

struct ContinuationWatch
  {
   int side;
   double edge, pullback, range;
   datetime ready, trigger;
  };

double ContinuationExtreme(const MqlRates &bar,int side)
  {
   return side==1?bar.high:-bar.low;
  }

bool FindContinuation(const MqlRates &m5[],ContinuationWatch &watch)
  {
   for(int b=0;b<=3;b++)
     {
      double width=PriorM5Range(m5,b+5);
      if(width<=0) continue;
      double high=m5[b+1].high,low=m5[b+1].low;
      for(int i=b+2;i<=b+4;i++)
        {
         high=MathMax(high,m5[i].high);
         low=MathMin(low,m5[i].low);
        }
      if(high-low>2.0*width) continue;
      int side=m5[b].close>high+0.1*width?1:m5[b].close<low-0.1*width?-1:0;
      if(side==0 || side*(m5[b].close-m5[b].open)<0.65*width) continue;
      // Confirm two successively higher/lower groups before the consolidation.
      double recentHigh=m5[b+5].high,recentLow=m5[b+5].low;
      double olderHigh=m5[b+8].high,olderLow=m5[b+8].low;
      for(int i=1;i<3;i++)
        {
         recentHigh=MathMax(recentHigh,m5[b+5+i].high);
         recentLow=MathMin(recentLow,m5[b+5+i].low);
         olderHigh=MathMax(olderHigh,m5[b+8+i].high);
         olderLow=MathMin(olderLow,m5[b+8+i].low);
        }
      if(side*(recentHigh-olderHigh)<=0 || side*(recentLow-olderLow)<=0) continue;
      watch.side=side;
      watch.edge=side==1?high:low;
      watch.range=width;
      watch.ready=m5[b].time+300;
      return true;
     }
   return false;
  }

ContinuationState EvaluateContinuation(const MqlRates &m5[],const MqlRates &m1[],ContinuationWatch &watch)
  {
   if(!FindContinuation(m5,watch)) return CT_WAIT_BREAK;
   const int side=watch.side;
   for(int i=0;i<ArraySize(m5) && m5[i].time>=watch.ready;i++)
      if(side*(m5[i].close-watch.edge)<=0) return CT_FAILED;
   if(m1[0].time+60>watch.ready+15*60) return CT_EXPIRED;

   int pullback=-1;
   double pivot=0;
   for(int i=ArraySize(m1)-2;i>=0;i--)
     {
      const MqlRates bar=m1[i];
      if(bar.time<watch.ready) continue;
      if(side*(bar.close-watch.edge)<=0) return CT_FAILED;
      if(pullback<0)
        {
         if(side*(bar.close-m1[i+1].close)>=0 || side*(bar.close-bar.open)>=0) continue;
         pullback=i;
         pivot=ContinuationExtreme(bar,side);
         watch.pullback=side==1?bar.low:bar.high;
         continue;
        }
      if(pullback-i>4) return CT_EXPIRED;
      double span=bar.high-bar.low;
      if(span>0 && side*(bar.close-bar.open)>=0.45*span && side*bar.close>pivot)
        {
         if(side*(bar.close-watch.edge)>1.25*watch.range) return CT_EXTENDED;
         watch.trigger=bar.time+60;
         return CT_CONFIRMED;
        }
      watch.pullback=side==1?MathMin(watch.pullback,bar.low):MathMax(watch.pullback,bar.high);
      pivot=MathMax(pivot,ContinuationExtreme(bar,side));
     }
   return pullback<0?CT_WAIT_PULLBACK:pullback>=4?CT_EXPIRED:CT_WAIT_TRIGGER;
  }

void UpdateContinuationWatch(const MqlRates &m5[],bool haveM5,datetime now,
                             string &label,string &levels,color &tint)
  {
   label="Menunggu candle M5/M1";
   levels="";
   tint=clrDimGray;
   MqlRates m1[];
   if(!haveM5 || !ClosedBars(PERIOD_M1,20,m1)) return;
   if(now<m1[0].time+60 || now-m1[0].time>=120) return;

   ContinuationWatch watch={};
   ContinuationState state=EvaluateContinuation(m5,m1,watch);
   string status="";
   switch(state)
     {
      case CT_WAIT_BREAK:    status="Tunggu breakout range M5"; break;
      case CT_WAIT_PULLBACK: status="Tunggu pullback pertama M1"; break;
      case CT_WAIT_TRIGGER:  status="Tunggu break dari pullback M1"; break;
      case CT_CONFIRMED:     status="Konfirmasi M1 "+TimeToString(watch.trigger,TIME_MINUTES); break;
      case CT_FAILED:        status="Batal · harga tutup kembali ke range"; break;
      case CT_EXTENDED:      status="Lewat · harga sudah terlalu jauh"; break;
      case CT_EXPIRED:       status="Jendela pemicu habis"; break;
     }
   label=(watch.side==1?"BUY · ":watch.side==-1?"SELL · ":"")+status;
   if(state==CT_CONFIRMED) tint=C'34,110,71';
   if(state==CT_FAILED || state==CT_EXTENDED) tint=C'159,57,48';
   if(watch.side!=0) levels="Batas range "+DoubleToString(watch.edge,_Digits);
   if(watch.pullback>0)
      levels+=(watch.side==1?" · Low M1 ":" · High M1 ")+DoubleToString(watch.pullback,_Digits);
  }
