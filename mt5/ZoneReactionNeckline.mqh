// Independent reversal setup. All pivots must be known before the M15 break.
enum NeckState
  {
   NECK_WAIT, NECK_WAIT_RETEST, NECK_WAIT_M1, NECK_READY, NECK_INVALID, NECK_EXPIRED
  };

struct NeckPattern
  {
   ReactionZone base;
   double neckline, stop;
   datetime trigger;
  };

double NeckPrice(const MqlRates &bar,int kind)
  {
   return kind==1?bar.high:bar.low;
  }

int NeckPivot(const MqlRates &m15[],int start,int kind)
  {
   for(int i=start;i<MathMin(start+7,ArraySize(m15)-1);i++)
     {
      double price=NeckPrice(m15[i],kind);
      if(m15[i-1].time-m15[i+1].time==1800 &&
         kind*(price-NeckPrice(m15[i-1],kind))>0 &&
         kind*(price-NeckPrice(m15[i+1],kind))>0) return i;
     }
   return -1;
  }

bool FindNeckPattern(const MqlRates &m15[],NeckPattern &pattern)
  {
   for(int b=0;b<4;b++)
     {
      double range=0;
      for(int i=b+2;i<b+10;i++) range+=m15[i].high-m15[i].low;
      range/=8;
      if(range<=0) continue;
      int side=m15[b].close>m15[b].open?1:-1;
      if(side*(m15[b].close-m15[b].open)<0.7*range) continue;
      int right=NeckPivot(m15,b+2,-side);
      if(right<0) continue;
      int bridge=NeckPivot(m15,right+1,side);
      if(bridge<0) continue;
      int head=NeckPivot(m15,bridge+1,-side);
      if(head<0) continue;
      int other=NeckPivot(m15,head+1,side);
      if(other<0) continue;
      int left=NeckPivot(m15,other+1,-side);
      if(left<0 || m15[b].time-m15[left].time!=(left-b)*900) continue;

      double headPrice=NeckPrice(m15[head],-side);
      double rightPrice=NeckPrice(m15[right],-side);
      double leftPrice=NeckPrice(m15[left],-side);
      if(side*(rightPrice-headPrice)<0.3*range || side*(leftPrice-headPrice)<0.3*range ||
         MathAbs(rightPrice-leftPrice)>range) continue;
      double neck=side==1?MathMax(m15[bridge].high,m15[other].high):
                          MathMin(m15[bridge].low,m15[other].low);
      if(side*(neck-rightPrice)<0.3*range || side*(m15[b].close-neck)<=0.1*range) continue;
      bool alreadyBroken=false;
      for(int j=right-1;j>b;j--)
         if(side*(m15[j].close-neck)>0.1*range) { alreadyBroken=true; break; }
      if(alreadyBroken) continue;

      const MqlRates base=m15[b+1];
      if(base.high-base.low<=0 || base.high-base.low>range ||
         rightPrice<base.low-0.5*range || rightPrice>base.high+0.5*range) continue;
      pattern.base.side=side;
      pattern.base.low=base.low;
      pattern.base.high=base.high;
      pattern.base.ready=m15[b].time+900;
      pattern.neckline=neck;
      return true;
     }
   return false;
  }

NeckState EvaluateNeckRetest(const MqlRates &m15[],const MqlRates &m1[],NeckPattern &pattern)
  {
   const int side=pattern.base.side;
   const double far=side==1?pattern.base.low:pattern.base.high;
   const double near=side==1?pattern.base.high:pattern.base.low;
   for(int i=0;i<ArraySize(m15) && m15[i].time>=pattern.base.ready;i++)
      if(side*(m15[i].close-far)<=0) return NECK_INVALID;
   if(m1[0].time+60>pattern.base.ready+45*60) return NECK_EXPIRED;

   int touch=-1;
   bool swept=false;
   double sweptLevel=0;
   for(int i=ArraySize(m1)-6;i>=0;i--)
     {
      const MqlRates bar=m1[i];
      if(bar.time<pattern.base.ready) continue;
      if(touch<0 && Touches(pattern.base,bar)) { touch=i; pattern.stop=far; }
      if(touch<0) continue;
      if(touch-i>=3) return NECK_EXPIRED;

      double extreme=NeckPrice(bar,-side);
      pattern.stop=side==1?MathMin(pattern.stop,extreme):MathMax(pattern.stop,extreme);
      double prior=NeckPrice(m1[i+1],-side);
      for(int j=i+2;j<=i+5;j++)
         prior=side==1?MathMin(prior,m1[j].low):MathMax(prior,m1[j].high);
      if(!swept && Touches(pattern.base,bar) && side*(extreme-prior)<0)
        { swept=true; sweptLevel=prior; }
      if(swept && side*(bar.close-near)>0 && side*(bar.close-sweptLevel)>0 &&
         side*(bar.close-bar.open)>0)
        { pattern.trigger=bar.time+60; return NECK_READY; }
     }
   if(touch<0) return NECK_WAIT_RETEST;
   return touch>=2?NECK_EXPIRED:NECK_WAIT_M1;
  }
