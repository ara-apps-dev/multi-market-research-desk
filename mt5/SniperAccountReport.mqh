int g_dailyEntryCount=-1,g_dailyPairEntryCount=-1;

int CountEntryOrders(ulong &orders[],int used)
  {
   // A partial fill can produce multiple deals for the same entry order.
   ArrayResize(orders,used);
   if(used>1 && !ArraySort(orders)) return -1;
   int count=0;
   for(int i=0;i<used;i++)
      if(i==0 || orders[i]!=orders[i-1]) count++;
   return count;
  }

void RefreshDailyEntries(const long magic,const long otherPairMagic)
  {
   g_dailyEntryCount=-1;
   g_dailyPairEntryCount=-1;
   datetime now=TimeTradeServer();
   if(now<=0) return;
   datetime start=StringToTime(TimeToString(now,TIME_DATE));
   if(start<=0 || !HistorySelect(start,now)) return;

   int total=HistoryDealsTotal(), used=0, pairUsed=0;
   ulong orders[], pairOrders[];
   if(ArrayResize(orders,total)<0 || ArrayResize(pairOrders,total)<0) return;
   for(int i=0;i<total;i++)
     {
      ulong deal=HistoryDealGetTicket(i);
      if(deal==0) return;
      long dealMagic=HistoryDealGetInteger(deal,DEAL_MAGIC);
      if((dealMagic!=magic && dealMagic!=otherPairMagic) ||
         HistoryDealGetString(deal,DEAL_SYMBOL)!=_Symbol) continue;
      long type=HistoryDealGetInteger(deal,DEAL_TYPE);
      if(type!=DEAL_TYPE_BUY && type!=DEAL_TYPE_SELL) continue;
      long entry=HistoryDealGetInteger(deal,DEAL_ENTRY);
      if(entry!=DEAL_ENTRY_IN && entry!=DEAL_ENTRY_INOUT) continue;
      ulong order=(ulong)HistoryDealGetInteger(deal,DEAL_ORDER);
      if(order==0) return;
      pairOrders[pairUsed++]=order;
      if(dealMagic==magic) orders[used++]=order;
     }

   g_dailyEntryCount=CountEntryOrders(orders,used);
   g_dailyPairEntryCount=CountEntryOrders(pairOrders,pairUsed);
  }

string DailyEntriesLabel()
  {
   return "Entry hari ini: "+(g_dailyEntryCount>=0?IntegerToString(g_dailyEntryCount):"Belum tersedia");
  }

bool StopRisk(ENUM_ORDER_TYPE side,string symbol,double lots,double entry,double sl,double &risk)
  {
   if(lots<=0 || entry<=0 || sl<=0 || (side==ORDER_TYPE_BUY?sl>=entry:sl<=entry)) return false;
   double pnl=0;
   if(!OrderCalcProfit(side,symbol,lots,entry,sl,pnl) || !MathIsValidNumber(pnl) || pnl>0) return false;
   risk=-pnl;
   return true;
  }

struct EntryDetails
  {
   ulong order;
   datetime time;
   double lots,price,sl,tp,risk;
   bool riskKnown;
  };

bool ReadEntryDetails(ulong positionId,string symbol,EntryDetails &details)
  {
   if(!HistorySelectByPosition(positionId)) return false;
   EntryDetails entry={};
   entry.riskKnown=true;
   for(int i=0;i<HistoryDealsTotal();i++)
     {
      ulong deal=HistoryDealGetTicket(i);
      if(deal==0) return false;
      long type=HistoryDealGetInteger(deal,DEAL_TYPE);
      if(type!=DEAL_TYPE_BUY && type!=DEAL_TYPE_SELL) continue;
      long direction=HistoryDealGetInteger(deal,DEAL_ENTRY);
      if(direction==DEAL_ENTRY_INOUT) return false;
      if(direction!=DEAL_ENTRY_IN) continue;
      ulong order=(ulong)HistoryDealGetInteger(deal,DEAL_ORDER);
      if(order==0 || (entry.order!=0 && entry.order!=order)) return false;
      double lots=HistoryDealGetDouble(deal,DEAL_VOLUME), price=HistoryDealGetDouble(deal,DEAL_PRICE);
      double sl=HistoryDealGetDouble(deal,DEAL_SL), tp=HistoryDealGetDouble(deal,DEAL_TP);
      if(lots<=0 || price<=0) return false;
      if(entry.order==0)
        {
         entry.order=order;
         entry.time=(datetime)HistoryDealGetInteger(deal,DEAL_TIME);
         entry.sl=sl;
         entry.tp=tp;
        }
      else if(entry.sl!=sl || entry.tp!=tp) return false;

      entry.lots+=lots;
      entry.price+=price*lots;
      double risk=0;
      if(!StopRisk(type==DEAL_TYPE_BUY?ORDER_TYPE_BUY:ORDER_TYPE_SELL,symbol,lots,price,sl,risk))
         entry.riskKnown=false;
      entry.risk+=risk;
     }
   if(entry.order==0) return false;
   entry.price/=entry.lots;
   details=entry;
   return true;
  }

string EntryMetadataPath(ulong order)
  {
   return "sniper_entry_"+AccountInfoString(ACCOUNT_SERVER)+"_"+
          IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))+"_"+_Symbol+"_"+IntegerToString((long)order)+".csv";
  }

void RecordEntryMetadata(ulong order,double risk,double equity,string evidence)
  {
   if(MQLInfoInteger(MQL_TESTER) || order==0 || equity<=0) return;
   string file=EntryMetadataPath(order), temp=file+".tmp";
   int handle=FileOpen(temp,FILE_WRITE|FILE_CSV|FILE_ANSI,',',CP_UTF8);
   if(handle==INVALID_HANDLE)
     {
      Print("Sniper: entry reporting metadata unavailable, error ",GetLastError());
      return;
     }
   StringReplace(evidence,","," ·");
   StringReplace(evidence,"\r"," ");
   StringReplace(evidence,"\n"," ");
   FileWrite(handle,DoubleToString(risk*100/equity,6),DoubleToString(risk,8),evidence);
   FileClose(handle);
   if(!FileMove(temp,0,file,FILE_REWRITE))
      Print("Sniper: entry reporting metadata not saved, error ",GetLastError());
  }

void ReadEntryMetadata(ulong order,string &pct,string &plannedRisk,string &evidence)
  {
   if(order==0) return;
   int handle=FileOpen(EntryMetadataPath(order),FILE_READ|FILE_CSV|FILE_ANSI|FILE_SHARE_READ,',',CP_UTF8);
   if(handle==INVALID_HANDLE) return;
   pct=FileReadString(handle);
   plannedRisk=FileReadString(handle);
   evidence=FileReadString(handle);
   FileClose(handle);
  }

struct ClosedDeal
  {
   ulong ticket,position;
   string side,reason;
   datetime time;
   double lots,price,net;
   EntryDetails entry;
   string riskPct,plannedRisk,evidence;
  };

const int SNIPER_HISTORY_DAYS=30;
const int SNIPER_HISTORY_LIMIT=100;
ClosedDeal g_closedDeals[];
bool g_historyAvailable=false;
ulong g_historyChecked=0;

void RefreshClosedDeals()
  {
   ulong nowMs=GetTickCount64();
   if(g_historyChecked!=0 && nowMs-g_historyChecked<15000) return;
   g_historyChecked=nowMs;
   ArrayResize(g_closedDeals,0);
   datetime now=TimeTradeServer();
   g_historyAvailable=now>0 && HistorySelect(now-SNIPER_HISTORY_DAYS*86400,now);
   if(!g_historyAvailable) return;
   // Capture exit deal data before changing the selected history to look up opening deals.
   ArrayResize(g_closedDeals,SNIPER_HISTORY_LIMIT);
   int count=0;
   for(int i=HistoryDealsTotal()-1;i>=0 && count<SNIPER_HISTORY_LIMIT;i--)
     {
      ulong ticket=HistoryDealGetTicket(i);
      if(ticket==0 || HistoryDealGetString(ticket,DEAL_SYMBOL)!=_Symbol) continue;
      long direction=HistoryDealGetInteger(ticket,DEAL_ENTRY);
      if(direction!=DEAL_ENTRY_OUT && direction!=DEAL_ENTRY_OUT_BY && direction!=DEAL_ENTRY_INOUT) continue;
      long type=HistoryDealGetInteger(ticket,DEAL_TYPE);
      if(type!=DEAL_TYPE_BUY && type!=DEAL_TYPE_SELL) continue;
      ClosedDeal deal={};
      deal.ticket=ticket;
      deal.position=(ulong)HistoryDealGetInteger(ticket,DEAL_POSITION_ID);
      deal.side=type==DEAL_TYPE_SELL?"BUY":"SELL";
      deal.reason=EnumToString((ENUM_DEAL_REASON)HistoryDealGetInteger(ticket,DEAL_REASON));
      if(direction==DEAL_ENTRY_INOUT) deal.reason="REVERSAL";
      deal.time=(datetime)HistoryDealGetInteger(ticket,DEAL_TIME);
      deal.lots=HistoryDealGetDouble(ticket,DEAL_VOLUME);
      deal.price=HistoryDealGetDouble(ticket,DEAL_PRICE);
      deal.net=HistoryDealGetDouble(ticket,DEAL_PROFIT)+HistoryDealGetDouble(ticket,DEAL_SWAP)+
               HistoryDealGetDouble(ticket,DEAL_COMMISSION)+HistoryDealGetDouble(ticket,DEAL_FEE);
      g_closedDeals[count++]=deal;
     }
   ArrayResize(g_closedDeals,count);

   for(int i=0;i<count;i++)
     {
      if(!ReadEntryDetails(g_closedDeals[i].position,_Symbol,g_closedDeals[i].entry)) continue;
      ReadEntryMetadata(g_closedDeals[i].entry.order,g_closedDeals[i].riskPct,
                        g_closedDeals[i].plannedRisk,g_closedDeals[i].evidence);
     }
  }

string KnownPrice(double level)
  {
   return level>0?DoubleToString(level,_Digits):"";
  }

void WriteClosedDeals(int file)
  {
   for(int i=0;i<ArraySize(g_closedDeals);i++)
     {
      ClosedDeal deal=g_closedDeals[i];
      FileWrite(file,"closed",IntegerToString((long)deal.ticket),_Symbol,deal.side,
                DoubleToString(deal.lots,8),KnownPrice(deal.entry.price),KnownPrice(deal.entry.sl),
                KnownPrice(deal.entry.tp),DoubleToString(deal.net,8),
                deal.entry.riskKnown?DoubleToString(deal.entry.risk,8):"",
                deal.riskPct,deal.plannedRisk,deal.evidence,
                deal.entry.time>0?TimeToString(deal.entry.time,TIME_DATE|TIME_SECONDS):"",
                deal.reason,KnownPrice(deal.price),TimeToString(deal.time,TIME_DATE|TIME_SECONDS),
                IntegerToString((long)deal.position));
     }
  }

string PendingEntryRisk()
  {
   long type=OrderGetInteger(ORDER_TYPE);
   bool buy=type==ORDER_TYPE_BUY_LIMIT || type==ORDER_TYPE_BUY_STOP || type==ORDER_TYPE_BUY_STOP_LIMIT;
   bool sell=type==ORDER_TYPE_SELL_LIMIT || type==ORDER_TYPE_SELL_STOP || type==ORDER_TYPE_SELL_STOP_LIMIT;
   if(!buy && !sell) return "";
   double entry=type==ORDER_TYPE_BUY_STOP_LIMIT || type==ORDER_TYPE_SELL_STOP_LIMIT?
                OrderGetDouble(ORDER_PRICE_STOPLIMIT):OrderGetDouble(ORDER_PRICE_OPEN);
   double risk=0;
   if(!StopRisk(buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL,OrderGetString(ORDER_SYMBOL),
                OrderGetDouble(ORDER_VOLUME_CURRENT),entry,OrderGetDouble(ORDER_SL),risk)) return "";
   return DoubleToString(risk,8);
  }

void WriteSniperAccountRows(int file)
  {
   for(int i=0;i<PositionsTotal();i++)
     {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0) continue;
      string symbol=PositionGetString(POSITION_SYMBOL);
      EntryDetails entry={};
      string pct="",plannedRisk="",evidence="";
      if(ReadEntryDetails((ulong)PositionGetInteger(POSITION_IDENTIFIER),symbol,entry) && symbol==_Symbol)
         ReadEntryMetadata(entry.order,pct,plannedRisk,evidence);
      string risk=entry.riskKnown?DoubleToString(entry.risk,8):"";
      FileWrite(file,"position",IntegerToString((long)ticket),PositionGetString(POSITION_SYMBOL),
                EnumToString((ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE)),
                PositionGetDouble(POSITION_VOLUME),PositionGetDouble(POSITION_PRICE_OPEN),
                PositionGetDouble(POSITION_SL),PositionGetDouble(POSITION_TP),
                PositionGetDouble(POSITION_PROFIT)+PositionGetDouble(POSITION_SWAP),risk,pct,plannedRisk,evidence,
                TimeToString((datetime)PositionGetInteger(POSITION_TIME),TIME_DATE|TIME_SECONDS));
     }
   for(int i=0;i<OrdersTotal();i++)
     {
      ulong ticket=OrderGetTicket(i);
      if(ticket==0) continue;
      FileWrite(file,"pending",IntegerToString((long)ticket),OrderGetString(ORDER_SYMBOL),
                EnumToString((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE)),
                OrderGetDouble(ORDER_VOLUME_CURRENT),OrderGetDouble(ORDER_PRICE_OPEN),
                OrderGetDouble(ORDER_SL),OrderGetDouble(ORDER_TP),"",PendingEntryRisk());
     }
   WriteClosedDeals(file);
  }
