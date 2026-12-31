// Read-only conversion from BID candle structure to broker trigger prices.
bool SniperPreviewQuote(datetime now,MqlTick &quote)
  {
   return SymbolInfoInteger(_Symbol,SYMBOL_CHART_MODE)==SYMBOL_CHART_MODE_BID &&
          SymbolInfoTick(_Symbol,quote) && quote.time>0 && now>=quote.time &&
          now-quote.time<=10 && quote.bid>0 && quote.ask>quote.bid;
  }

string SniperQuoteText(const MqlTick &quote)
  {
   return "Bid "+DoubleToString(quote.bid,_Digits)+" · Ask "+DoubleToString(quote.ask,_Digits)+
          " · Spread "+DoubleToString(quote.ask-quote.bid,_Digits);
  }

string SniperWickContact(int side,double low,double high,datetime ready,const MqlRates &bar)
  {
   if(bar.time<ready || bar.low>high || bar.high<low) return "Zona belum tersentuh pada M1 terakhir";
   bool wickOnly=side==1?MathMin(bar.open,bar.close)>high:MathMax(bar.open,bar.close)<low;
   return wickOnly?"Hanya wick menyentuh zona · cek konfirmasi M1":"Range M1 menyentuh zona · cek konfirmasi M1";
  }

string SniperLimitLevels(int side,double near,double far,double targetBid,const MqlTick &quote,
                         double tick,double minDistance,double maxSpread,string &status)
  {
   const double spread=quote.ask-quote.bid;
   status="";
   if(tick<=0 || spread<=0) { status="Spesifikasi tick belum tersedia"; return ""; }
   if(spread>maxSpread) { status="Spread melewati batas"; return ""; }
   if(targetBid<=0) { status="Belum ada zona lawan untuk TP"; return ""; }
   double entry=NormalizeDouble((side==1?MathFloor((near+spread)/tick):MathCeil(near/tick))*tick,_Digits);
   double stop=NormalizeDouble((side==1?MathFloor((far-tick)/tick):
                                                MathCeil((far+spread+tick)/tick))*tick,_Digits);
   double target=NormalizeDouble((side==1?MathFloor((targetBid-tick)/tick):
                                                  MathCeil((targetBid+spread+tick)/tick))*tick,_Digits);
   const double distance=MathMax(tick,minDistance);
   double gap=side==1?quote.ask-entry:entry-quote.bid;
   if(stop<=0 || target<=0 || side*(entry-stop)<distance || side*(target-entry)<distance)
      { status="Jarak SL atau TP belum layak"; return ""; }
   double rr=side*(target-entry)/(side*(entry-stop));
   string order=side==1?"Buy Limit":"Sell Limit";
   if(gap<distance) status="Level Limit terlalu dekat atau sudah terlewati";
   else if(side*(target-(side==1?quote.bid:quote.ask))<=0) status="Harga sudah melewati TP referensi";
   else if(rr<1.0) status="R:R harga di bawah 1";
   else status="Pratinjau sentuhan zona · tanpa konfirmasi";
   return order+" "+DoubleToString(entry,_Digits)+" · SL "+DoubleToString(stop,_Digits)+
          " · TP "+DoubleToString(target,_Digits)+" · R:R "+DoubleToString(rr,2);
  }
