//+------------------------------------------------------------------+
//| ResearchFeedExporter.mq5                                         |
//| Read-only closed-candle export for independent source comparison. |
//| No login identifier, credentials, or order functions.             |
//+------------------------------------------------------------------+
#property copyright "Multi-Market Research Desk - research only"
#property version   "1.30"
#property description "Exports closed candles and read-only broker/account profile; no orders."
#property indicator_chart_window
#property indicator_plots 0

input string InpSourceLabel = "MT5_BROKER"; // user-editable feed label
input int    InpRefreshSeconds = 5;          // update after new closed candles
input int    InpHistoryBars = 300;           // retained closed bars per timeframe

string SafeSymbol(string symbol)
  {
   StringReplace(symbol, "/", "_");
   StringReplace(symbol, "\\", "_");
   StringReplace(symbol, ":", "_");
   return symbol;
  }

bool WriteTimeframe(const int handle, const ENUM_TIMEFRAMES timeframe,
                    const string timeframe_name, const datetime collected_utc,
                    const long server_utc_offset)
  {
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   int copied = CopyRates(_Symbol, timeframe, 1, InpHistoryBars, rates);
   if(copied <= 0)
      return false;

   for(int i = 0; i < copied; i++)
      FileWrite(handle,
                InpSourceLabel,
                _Symbol,
                timeframe_name,
                TimeToString(rates[i].time, TIME_DATE | TIME_SECONDS),
                (long)collected_utc,
                server_utc_offset,
                DoubleToString(rates[i].open, _Digits),
                DoubleToString(rates[i].high, _Digits),
                DoubleToString(rates[i].low, _Digits),
                DoubleToString(rates[i].close, _Digits),
                (long)rates[i].tick_volume,
                rates[i].spread);
   return true;
  }

string AccountTradeModeName(const long mode)
  {
   if(mode == ACCOUNT_TRADE_MODE_DEMO) return "DEMO";
   if(mode == ACCOUNT_TRADE_MODE_REAL) return "REAL";
   if(mode == ACCOUNT_TRADE_MODE_CONTEST) return "CONTEST";
   return "UNKNOWN";
  }

string AccountMarginModeName(const long mode)
  {
   if(mode == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) return "HEDGING";
   if(mode == ACCOUNT_MARGIN_MODE_RETAIL_NETTING) return "NETTING";
   return "UNKNOWN";
  }

void ExportBrokerProfile()
  {
   string filename = "broker_profile_" + SafeSymbol(_Symbol) + ".csv";
   int handle = FileOpen(filename, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(handle == INVALID_HANDLE)
     {
      Print("ResearchFeedExporter: cannot write ", filename, ", error ", GetLastError());
      return;
     }

   MqlTick tick;
   bool has_tick = SymbolInfoTick(_Symbol, tick);
   long collected_utc = (long)TimeGMT();
   long trade_mode = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_MODE);
   FileWrite(handle, "schema", "collected_utc_epoch", "account_mode", "account_server",
             "account_currency", "account_login", "balance", "equity", "free_margin", "leverage", "account_margin_mode",
             "account_trade_allowed", "terminal_trade_allowed", "symbol", "symbol_trade_mode", "digits", "point",
             "contract_size", "tick_size", "tick_value", "volume_min", "volume_max",
             "volume_step", "stops_level", "order_mode", "execution_mode", "filling_mode",
             "bid", "ask", "spread_points");
   FileWrite(handle, "mt5-broker-profile-v1", collected_utc,
             AccountTradeModeName(AccountInfoInteger(ACCOUNT_TRADE_MODE)),
             AccountInfoString(ACCOUNT_SERVER), AccountInfoString(ACCOUNT_CURRENCY),
             (long)AccountInfoInteger(ACCOUNT_LOGIN),
             DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 8),
             DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 8),
             DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 8),
             (long)AccountInfoInteger(ACCOUNT_LEVERAGE),
             AccountMarginModeName(AccountInfoInteger(ACCOUNT_MARGIN_MODE)),
             (long)AccountInfoInteger(ACCOUNT_TRADE_ALLOWED),
             (long)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED), _Symbol, trade_mode,
             _Digits, DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_POINT), 10),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_CONTRACT_SIZE), 8),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE), 10),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE), 8),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), 8),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX), 8),
             DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP), 8),
             SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL),
             SymbolInfoInteger(_Symbol, SYMBOL_ORDER_MODE),
             SymbolInfoInteger(_Symbol, SYMBOL_TRADE_EXEMODE),
             SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE),
             has_tick ? DoubleToString(tick.bid, _Digits) : "0",
             has_tick ? DoubleToString(tick.ask, _Digits) : "0",
             has_tick ? (long)MathRound((tick.ask - tick.bid) / SymbolInfoDouble(_Symbol, SYMBOL_POINT)) : -1);
   FileFlush(handle);
   FileClose(handle);
  }

void ExportClosedCandles()
  {
   string filename = "research_feed_" + SafeSymbol(_Symbol) + ".csv";
   int handle = FileOpen(filename, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(handle == INVALID_HANDLE)
     {
      Print("ResearchFeedExporter: cannot write ", filename, ", error ", GetLastError());
      return;
     }

   datetime collected_utc = TimeGMT();
   long server_utc_offset = (long)(TimeTradeServer() - collected_utc);
   FileWrite(handle, "source", "symbol", "timeframe", "bar_open_server_time",
             "collected_utc_epoch", "server_utc_offset_seconds", "open", "high",
             "low", "close", "tick_volume", "spread_points");

   int written = 0;
   if(WriteTimeframe(handle, PERIOD_M1, "M1", collected_utc, server_utc_offset)) written++;
   if(WriteTimeframe(handle, PERIOD_M5, "M5", collected_utc, server_utc_offset)) written++;
   if(WriteTimeframe(handle, PERIOD_M15, "M15", collected_utc, server_utc_offset)) written++;
   if(WriteTimeframe(handle, PERIOD_H1, "H1", collected_utc, server_utc_offset)) written++;
   FileFlush(handle);
   FileClose(handle);

   if(written != 4)
      Print("ResearchFeedExporter: ", _Symbol, " exported history for ", written,
            "/4 closed timeframes; more history may be needed.");
  }

int OnInit()
  {
   if(InpRefreshSeconds < 1 || InpHistoryBars < 50 || InpHistoryBars > 2000
      || StringLen(InpSourceLabel) < 1)
      return INIT_PARAMETERS_INCORRECT;
   EventSetTimer(InpRefreshSeconds);
   ExportClosedCandles();
   ExportBrokerProfile();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
  }

void OnTimer()
  {
   ExportClosedCandles();
   ExportBrokerProfile();
  }

int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
  {
   return rates_total;
  }
