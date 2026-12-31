// Read-only Sniper observations and account reporting.
double PriorM5Range(const MqlRates &bars[],int start)
  {
   double sum=0;
   for(int i=start;i<start+8;i++) sum+=bars[i].high-bars[i].low;
   return sum/8;
  }

void MapWatchZones(const MqlRates &m5[],const Zone &original[],Zone &flips[],Zone &bases[])
  {
   for(int z=0;z<ArraySize(original);z++)
     {
      if(original[z].kind!="Support" && original[z].kind!="Resistance") continue;
      int side=-original[z].side;
      double edge=side==1?original[z].high:original[z].low;
      for(int i=ArraySize(m5)-1;i>=0;i--)
        {
         if(m5[i].time<original[z].ready || side*(m5[i].close-edge)<0) continue;
         if(i<=8 && side*(m5[i].close-edge)>0 &&
            side*(m5[i].close-m5[i].open)>=0.6*PriorM5Range(m5,i+1))
            AddZone(flips,side,original[z].low,original[z].high,m5[i].time+300,
                    side==1?"R → S":"S → R");
         break;
        }
     }

   for(int i=0;i+10<ArraySize(m5);i++)
     {
      double range=PriorM5Range(m5,i+3);
      if(range<=0) continue;
      MqlRates impulse=m5[i], nearBase=m5[i+1], farBase=m5[i+2];
      if(nearBase.high-nearBase.low>0.75*range || farBase.high-farBase.low>0.75*range ||
         MathMax(nearBase.low,farBase.low)>=MathMin(nearBase.high,farBase.high)) continue;
      double high=MathMax(nearBase.high,farBase.high), low=MathMin(nearBase.low,farBase.low);
      if(impulse.open<low || impulse.open>high) continue;
      if(impulse.close>high+0.25*range && impulse.close-impulse.open>=range)
         AddZone(bases,1,low,high,impulse.time+300,"Demand");
      if(impulse.close<low-0.25*range && impulse.open-impulse.close>=range)
         AddZone(bases,-1,low,high,impulse.time+300,"Supply");
     }
  }

string WatchSummary(const Zone &zones[],const MqlRates &m5[],const MqlRates &m1[],double bid)
  {
   double bestDistance=DBL_MAX;
   int best=-1;
   for(int i=0;i<ArraySize(zones);i++)
     {
      if(!ZoneActive(zones[i],m5)) continue;
      double distance=MathMax(0.0,MathMax(zones[i].low-bid,bid-zones[i].high));
      if(distance>=bestDistance) continue;
      bestDistance=distance;
      best=i;
     }
   if(best<0) return "Belum ada zona aktif";
   Zone zone=zones[best];
   string signal=Response(zone,m1[0],m1[1]);
   return zone.kind+" "+DoubleToString(zone.low,_Digits)+"–"+DoubleToString(zone.high,_Digits)+
          " · "+(signal==""?"Tunggu M1":signal);
  }

#include "SniperAccountReport.mqh"
