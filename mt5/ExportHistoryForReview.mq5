//+------------------------------------------------------------------+
//| ExportHistoryForReview.mq5                                       |
//| One-shot, read-only historical OHLC export for offline research.  |
//| No account access and no order functions.                         |
//+------------------------------------------------------------------+
#property copyright "Multi-Market Research Desk - research only"
#property version   "1.00"
#property script_show_inputs

input int InpLookbackDays = 30; // historical window (30 first; 90 needs DST review)

string SafeSymbol(string symbol)
  {
   StringReplace(symbol, "/", "_");
   StringReplace(symbol, "\\", "_");
   StringReplace(symbol, ":", "_");
   return symbol;
  }

bool WriteTimeframe(const int handle, const ENUM_TIMEFRAMES timeframe,
                    const string label, const datetime from_time,
                    const datetime to_time, const long offset_seconds,
                    int &total, datetime &oldest, datetime &newest)
  {
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   ResetLastError();
   int copied = CopyRates(_Symbol, timeframe, from_time, to_time, rates);
   if(copied <= 0)
     {
      Print("History export: no ", label, " candles (error ", GetLastError(), ")");
      return false;
     }
   for(int i = 0; i < copied; i++)
     {
      FileWrite(handle, _Symbol, label,
                TimeToString(rates[i].time, TIME_DATE | TIME_SECONDS),
                offset_seconds,
                DoubleToString(rates[i].open, _Digits),
                DoubleToString(rates[i].high, _Digits),
                DoubleToString(rates[i].low, _Digits),
                DoubleToString(rates[i].close, _Digits),
                (long)rates[i].tick_volume, rates[i].spread);
     }
   total += copied;
   oldest = rates[0].time;
   newest = rates[copied - 1].time;
   Print("History export: ", _Symbol, " ", label, " bars=", copied,
         " server range ", TimeToString(oldest, TIME_DATE | TIME_MINUTES),
         " .. ", TimeToString(newest, TIME_DATE | TIME_MINUTES));
   return true;
  }

void OnStart()
  {
   if(InpLookbackDays < 1 || InpLookbackDays > 90)
     {
      Print("History export: choose 1..90 days.");
      return;
     }
   datetime current_bar = iTime(_Symbol, PERIOD_M1, 0);
   if(current_bar <= 0)
     {
      Print("History export: current M1 bar unavailable.");
      return;
     }
   datetime to_time = current_bar - 1;
   datetime from_time = to_time - InpLookbackDays * 86400;
   long offset_seconds = (long)(TimeCurrent() - TimeGMT());
   string output = StringFormat("historical_review_%dd_%s.csv",
                                InpLookbackDays, SafeSymbol(_Symbol));
   int handle = FileOpen(output, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(handle == INVALID_HANDLE)
     {
      Print("History export: cannot open ", output, " error ", GetLastError());
      return;
     }
   FileWrite(handle, "symbol", "timeframe", "bar_open_server_time",
             "current_server_utc_offset_seconds", "open", "high", "low", "close",
             "tick_volume", "spread_points");

   int total = 0;
   datetime oldest = 0, newest = 0;
   bool ok = true;
   ok &= WriteTimeframe(handle, PERIOD_M1, "M1", from_time, to_time,
                        offset_seconds, total, oldest, newest);
   ok &= WriteTimeframe(handle, PERIOD_M5, "M5", from_time, to_time,
                        offset_seconds, total, oldest, newest);
   ok &= WriteTimeframe(handle, PERIOD_M15, "M15", from_time, to_time,
                        offset_seconds, total, oldest, newest);
   ok &= WriteTimeframe(handle, PERIOD_H1, "H1", from_time, to_time,
                        offset_seconds, total, oldest, newest);
   FileFlush(handle);
   FileClose(handle);
   Print("History export finished: ", output, " rows=", total,
         " requested_days=", InpLookbackDays,
         " current_server_utc_offset_seconds=", offset_seconds,
         " result=", ok ? "OK" : "PARTIAL",
         ". CSV contains broker server timestamps; verify historical DST before UTC-based replay.");
  }
