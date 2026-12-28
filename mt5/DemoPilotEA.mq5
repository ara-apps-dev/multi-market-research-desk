//+------------------------------------------------------------------+
//| DemoPilotEA.mq5                                                  |
//| Isolated DEMO-only receiver for the deterministic Python pilot.   |
//| This file is separate from the research visualization indicator.  |
//+------------------------------------------------------------------+
#property copyright "Multi-Market Research Desk - DEMO pilot"
#property version   "1.00"
#property strict

#include <Trade/Trade.mqh>

input bool   InpDemoExecutionEnabled = false; // explicit DEMO activation
input bool   InpKillSwitchActive     = true;  // leave true to block all orders
input bool   InpJournalGateSelfTestOnly = false; // test journal failure; never starts timer or trades
input long   InpAllowedLogin         = 0; // set the authorized DEMO login before activation
input string InpAllowedServer        = "FBS-Demo";
input string InpAllowedCurrency      = "USD";
input double InpDailyLossLimitUSD     = 5.0;
input double InpPerTradeRiskPct      = 10.0;
input double InpMaxSpreadPriceBTC    = 30.0;
input double InpMaxSpreadPriceXAU    = 0.60;
input long   InpMagicNumber          = 28122813;
input int    InpMaxDeviationPoints   = 100;
input int    InpIntentMaxAgeSeconds  = 15;
input string InpIntentFile           = "demo_pilot_intent.csv";
input string InpActivationFile       = "demo_pilot_activation.csv";
input string InpJournalFile          = "demo_pilot_events.csv";

CTrade g_trade;
string g_server = "";
string g_instance_lock = "MMP_DEMO_PILOT_EA_INSTANCE";
bool   g_instance_owned = false;

struct IntentRow
  {
   string schema, state, id, server, mode, symbol, direction, candidate;
   long login, written, asof, expires;
   double volume, entry_low, entry_high, reference_entry, stop, target, risk_budget;
  };

bool AllowedSymbol(const string symbol)
  {
   return symbol == "BTCUSD" || symbol == "XAUUSD";
  }

bool ActivationAllowed()
  {
   int handle = FileOpen(InpActivationFile, FILE_READ | FILE_CSV | FILE_ANSI | FILE_SHARE_READ, ',');
   if(handle == INVALID_HANDLE) return false;
   for(int i = 0; i < 5 && !FileIsEnding(handle); i++) FileReadString(handle);
   if(FileIsEnding(handle)) { FileClose(handle); return false; }
   string schema = FileReadString(handle);
   bool enabled = FileReadString(handle) == "1";
   long login = (long)StringToInteger(FileReadString(handle));
   string server = FileReadString(handle);
   string mode = FileReadString(handle);
   FileClose(handle);
   return schema == "demo-pilot-activation-v1" && enabled && login == InpAllowedLogin
          && server == InpAllowedServer && mode == "DEMO";
  }

bool JournalToFile(const string journal_file, const string event_type, const string intent_id,
                   const string symbol, const ulong ticket, const double volume, const double price,
                   const double profit, const double commission, const double swap,
                   const uint retcode, const string detail)
  {
   int flags = FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_SHARE_READ;
   int handle = FileOpen(journal_file, flags, ',');
   if(handle == INVALID_HANDLE)
     {
      handle = FileOpen(journal_file, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
      if(handle == INVALID_HANDLE)
        {
         Print("DemoPilotEA: journal write failed, error ", GetLastError());
         return false;
        }
     }
   if(FileSize(handle) == 0)
     {
      uint header_chars = FileWrite(handle, "schema", "event_type", "utc_epoch", "account_login", "server",
                                    "symbol", "intent_id", "ticket", "magic", "volume", "price",
                                    "profit", "commission", "swap", "retcode", "detail");
      if(header_chars == 0)
        {
         Print("DemoPilotEA: journal header write failed, error ", GetLastError());
         FileClose(handle);
         return false;
        }
     }
   FileSeek(handle, 0, SEEK_END);
   uint event_chars = FileWrite(handle, "demo-pilot-event-v1", event_type, (long)TimeGMT(),
                                (long)AccountInfoInteger(ACCOUNT_LOGIN), g_server, symbol, intent_id,
                                (long)ticket, InpMagicNumber, DoubleToString(volume, 8),
                                DoubleToString(price, 10), DoubleToString(profit, 8),
                                DoubleToString(commission, 8), DoubleToString(swap, 8), retcode, detail);
   FileFlush(handle);
   bool write_ok = event_chars > 0 && FileSize(handle) > 0;
   FileClose(handle);
   if(!write_ok)
      Print("DemoPilotEA: journal event write failed, error ", GetLastError());
   return write_ok;
  }

bool Journal(const string event_type, const string intent_id, const string symbol,
             const ulong ticket, const double volume, const double price,
             const double profit, const double commission, const double swap,
             const uint retcode, const string detail)
  {
   return JournalToFile(InpJournalFile, event_type, intent_id, symbol, ticket, volume, price,
                        profit, commission, swap, retcode, detail);
  }

bool PreSubmitAuditGate(const string intent_id, const string symbol,
                        const double volume, const double price, const string direction,
                        const string journal_file)
  {
   if(!JournalToFile(journal_file, "PRE_SUBMIT", intent_id, symbol, 0, volume, price,
                     0, 0, 0, 0, direction))
     {
      Print("DemoPilotEA: pre-submit audit failed; broker request blocked.");
      return false;
     }
   return true;
  }

bool ReadIntent(IntentRow &row)
  {
   int handle = FileOpen(InpIntentFile, FILE_READ | FILE_CSV | FILE_ANSI | FILE_SHARE_READ, ',');
   if(handle == INVALID_HANDLE)
      return false;
   // Skip the fixed 19-column header.
   for(int i = 0; i < 19 && !FileIsEnding(handle); i++) FileReadString(handle);
   if(FileIsEnding(handle))
     {
      FileClose(handle);
      return false;
     }
   row.schema = FileReadString(handle);
   row.state = FileReadString(handle);
   row.id = FileReadString(handle);
   row.login = (long)StringToInteger(FileReadString(handle));
   row.server = FileReadString(handle);
   row.mode = FileReadString(handle);
   row.symbol = FileReadString(handle);
   row.direction = FileReadString(handle);
   row.written = (long)StringToInteger(FileReadString(handle));
   row.asof = (long)StringToInteger(FileReadString(handle));
   row.expires = (long)StringToInteger(FileReadString(handle));
   row.volume = StringToDouble(FileReadString(handle));
   row.entry_low = StringToDouble(FileReadString(handle));
   row.entry_high = StringToDouble(FileReadString(handle));
   row.reference_entry = StringToDouble(FileReadString(handle));
   row.stop = StringToDouble(FileReadString(handle));
   row.target = StringToDouble(FileReadString(handle));
   row.risk_budget = StringToDouble(FileReadString(handle));
   row.candidate = FileReadString(handle);
   FileClose(handle);
   return row.schema == "demo-pilot-intent-v1";
  }

string IntentGlobal(const string id)
  {
   return "MMP_I_" + id;
  }

bool AlreadyAttempted(const string id)
  {
   return id == "" || GlobalVariableCheck(IntentGlobal(id));
  }

void MarkAttempted(const string id)
  {
   GlobalVariableSet(IntentGlobal(id), (double)TimeGMT());
  }

bool DailyLossState(double &loss, double &budget)
  {
   datetime now_server = TimeTradeServer();
   datetime day_start = StringToTime(TimeToString(now_server, TIME_DATE));
   if(day_start <= 0 || !HistorySelect(day_start, now_server))
      return false;
   double net_today = 0.0;
   for(int i = 0; i < HistoryDealsTotal(); i++)
     {
      ulong deal = HistoryDealGetTicket(i);
      if(deal == 0) continue;
      net_today += HistoryDealGetDouble(deal, DEAL_PROFIT)
                   + HistoryDealGetDouble(deal, DEAL_COMMISSION)
                   + HistoryDealGetDouble(deal, DEAL_SWAP)
                   + HistoryDealGetDouble(deal, DEAL_FEE);
     }
   double start_balance = AccountInfoDouble(ACCOUNT_BALANCE) - net_today;
   if(start_balance <= 0.0) return false;
   loss = MathMax(0.0, start_balance - AccountInfoDouble(ACCOUNT_EQUITY));
   budget = InpDailyLossLimitUSD;
   return true;
  }

bool EvaluateAndSend(const IntentRow &row)
  {
   string reason = "";
   if(!InpDemoExecutionEnabled || InpKillSwitchActive || !ActivationAllowed())
      reason = "PILOT_DISABLED_OR_KILL_SWITCH";
   else if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO || row.mode != "DEMO")
      reason = "ACCOUNT_NOT_DEMO";
   else if((long)AccountInfoInteger(ACCOUNT_LOGIN) != InpAllowedLogin || row.login != InpAllowedLogin)
      reason = "ACCOUNT_LOGIN_MISMATCH";
   else if(AccountInfoString(ACCOUNT_SERVER) != InpAllowedServer || row.server != InpAllowedServer)
      reason = "ACCOUNT_SERVER_MISMATCH";
   else if(AccountInfoString(ACCOUNT_CURRENCY) != InpAllowedCurrency)
      reason = "ACCOUNT_CURRENCY_MISMATCH";
   else if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED))
      reason = "TERMINAL_OR_ACCOUNT_TRADE_DISABLED";
   else if(row.state != "PLAN" || !AllowedSymbol(row.symbol))
      reason = "NO_VALID_PLAN_OR_SYMBOL";
   else if(row.written <= 0 || TimeGMT() - row.written > InpIntentMaxAgeSeconds || TimeGMT() < row.written - 5)
      reason = "INTENT_STALE_OR_FUTURE";
   else if(TimeGMT() >= row.expires || row.asof > TimeGMT() + 5)
      reason = "SETUP_EXPIRED_OR_BAD_CLOCK";
   else if(AlreadyAttempted(row.id))
      reason = "DUPLICATE_INTENT";

   if(reason != "")
     {
      string log_key = "MMP_L_" + row.id;
      bool log_once = row.id == "" || !GlobalVariableCheck(log_key);
      if(row.id != "" && reason != "PILOT_DISABLED_OR_KILL_SWITCH") MarkAttempted(row.id);
      if(log_once)
        {
         if(row.id != "") GlobalVariableSet(log_key, (double)TimeGMT());
         Journal("BLOCKED", row.id, row.symbol, 0, row.volume, 0, 0, 0, 0, 0, reason);
        }
      return false;
     }

   if(PositionsTotal() != 0 || OrdersTotal() != 0)
     {
      MarkAttempted(row.id);
      Journal("BLOCKED", row.id, row.symbol, 0, row.volume, 0, 0, 0, 0, 0,
              "POSITION_OR_PENDING_ORDER_ALREADY_EXISTS");
      return false;
     }

   if(row.direction != "UP" && row.direction != "DOWN")
     {
      MarkAttempted(row.id);
      Journal("BLOCKED", row.id, row.symbol, 0, row.volume, 0, 0, 0, 0, 0, "BAD_DIRECTION");
      return false;
     }
   if(!SymbolSelect(row.symbol, true))
     {
      MarkAttempted(row.id);
      Journal("BLOCKED", row.id, row.symbol, 0, row.volume, 0, 0, 0, 0, 0, "SYMBOL_UNAVAILABLE");
      return false;
     }

   double bid = SymbolInfoDouble(row.symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(row.symbol, SYMBOL_ASK);
   double point = SymbolInfoDouble(row.symbol, SYMBOL_POINT);
   double tick = SymbolInfoDouble(row.symbol, SYMBOL_TRADE_TICK_SIZE);
   double tick_value = SymbolInfoDouble(row.symbol, SYMBOL_TRADE_TICK_VALUE);
   double min_volume = SymbolInfoDouble(row.symbol, SYMBOL_VOLUME_MIN);
   double max_volume = SymbolInfoDouble(row.symbol, SYMBOL_VOLUME_MAX);
   double volume_step = SymbolInfoDouble(row.symbol, SYMBOL_VOLUME_STEP);
   int stops_level = (int)SymbolInfoInteger(row.symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double spread = ask - bid;
   double max_spread = row.symbol == "BTCUSD" ? InpMaxSpreadPriceBTC : InpMaxSpreadPriceXAU;
   if(bid <= 0 || ask < bid || point <= 0 || tick <= 0 || tick_value <= 0 || volume_step <= 0)
      reason = "INVALID_LIVE_SYMBOL_SPEC_OR_QUOTE";
   else if(spread > max_spread)
      reason = "SPREAD_LIMIT";
   else if(row.volume < min_volume || row.volume > max_volume || row.volume <= 0)
      reason = "VOLUME_OUTSIDE_BROKER_LIMITS";
   else if(MathAbs(row.volume / volume_step - MathRound(row.volume / volume_step)) > 1e-6)
      reason = "VOLUME_STEP_MISMATCH";

   double entry = row.direction == "UP" ? ask : bid;
   if(reason == "" && (row.entry_low <= 0 || row.entry_high <= row.entry_low ||
                        row.reference_entry <= 0 || entry < row.entry_low || entry > row.entry_high))
      reason = "PRICE_OUTSIDE_ENTRY_ZONE";
   if(reason == "" && row.direction == "UP" && entry > row.reference_entry)
      reason = "ENTRY_WORSE_THAN_PLANNED";
   if(reason == "" && row.direction == "DOWN" && entry < row.reference_entry)
      reason = "ENTRY_WORSE_THAN_PLANNED";
   double min_distance = MathMax(stops_level * point, tick);
   if(reason == "" && row.direction == "UP" && (row.stop >= bid - min_distance || row.target <= ask + min_distance))
      reason = "BUY_STOPS_TOO_CLOSE_OR_WRONG_SIDE";
   if(reason == "" && row.direction == "DOWN" && (row.stop <= ask + min_distance || row.target >= bid - min_distance))
      reason = "SELL_STOPS_TOO_CLOSE_OR_WRONG_SIDE";

   ENUM_ORDER_TYPE order_type = row.direction == "UP" ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double stop_pnl = 0, margin = 0;
   if(reason == "" && !OrderCalcProfit(order_type, row.symbol, row.volume, entry, row.stop, stop_pnl))
      reason = "STOP_RISK_CALC_FAILED";
   double costs_allowance = spread * tick_value / tick * row.volume * 2.0;
   double worst_loss = MathAbs(stop_pnl) + costs_allowance;
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double day_loss = 0.0, daily_budget = 0.0;
   double trade_budget = equity * InpPerTradeRiskPct / 100.0;
   if(reason == "" && !DailyLossState(day_loss, daily_budget))
      reason = "DAILY_HISTORY_UNAVAILABLE";
   if(reason == "" && (worst_loss > trade_budget || worst_loss > row.risk_budget ||
                        worst_loss + day_loss > daily_budget))
      reason = "RISK_CAP_INCLUDING_DAILY_LIMIT";
   if(reason == "" && (!OrderCalcMargin(order_type, row.symbol, row.volume, entry, margin)
                        || margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE)))
      reason = "MARGIN_PREFLIGHT_FAILED";
   if(reason != "")
     {
      MarkAttempted(row.id);
      Journal("BLOCKED", row.id, row.symbol, 0, row.volume, entry, 0, 0, 0, 0, reason);
      return false;
     }

   if(!g_trade.SetTypeFillingBySymbol(row.symbol))
     {
      MarkAttempted(row.id);
      Journal("BLOCKED", row.id, row.symbol, 0, row.volume, entry, 0, 0, 0, 0,
              "FILL_MODE_UNAVAILABLE");
      return false;
     }
   MarkAttempted(row.id); // persist before the broker call: never auto-retry an uncertain request
   if(!PreSubmitAuditGate(row.id, row.symbol, row.volume, entry, row.direction, InpJournalFile))
      return false;
   g_trade.SetExpertMagicNumber(InpMagicNumber);
   g_trade.SetDeviationInPoints(InpMaxDeviationPoints);
   string comment = "MMP:" + StringSubstr(row.id, 0, 24);
   bool sent = row.direction == "UP"
               ? g_trade.Buy(row.volume, row.symbol, 0.0, row.stop, row.target, comment)
               : g_trade.Sell(row.volume, row.symbol, 0.0, row.stop, row.target, comment);
   Journal(sent ? "REQUEST_ACCEPTED" : "REQUEST_REJECTED", row.id, row.symbol,
           g_trade.ResultOrder(), g_trade.ResultVolume(), g_trade.ResultPrice(),
           0, 0, 0, g_trade.ResultRetcode(), g_trade.ResultRetcodeDescription());
   return sent;
  }

int OnInit()
  {
   g_server = AccountInfoString(ACCOUNT_SERVER);
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO ||
      (long)AccountInfoInteger(ACCOUNT_LOGIN) != InpAllowedLogin || g_server != InpAllowedServer ||
      AccountInfoString(ACCOUNT_CURRENCY) != InpAllowedCurrency)
     {
      Print("DemoPilotEA: exact demo account check failed; no orders.");
      return INIT_FAILED;
     }
   if(InpJournalGateSelfTestOnly)
     {
      if(!FileIsExist(InpIntentFile))
        {
         Print("DemoPilotEA: SELF_TEST_SETUP_BLOCKED; intent file is not available.");
         return INIT_FAILED;
        }
      // The existing intent CSV is a regular file, so a child path beneath it
      // cannot be opened or created as a journal file.
      string fail_path = InpIntentFile + "/__mmp_journal_gate_selftest/events.csv";
      bool audit_allowed = PreSubmitAuditGate("SELFTEST", "BTCUSD", 0.0, 0.0,
                                              "EXPECTED_WRITE_FAILURE", fail_path);
      if(!audit_allowed)
         Print("DemoPilotEA: FAIL_CLOSED_SELF_TEST_PASS; no timer or broker request started.");
      else
         Print("DemoPilotEA: FAIL_CLOSED_SELF_TEST_FAIL; test path was unexpectedly writable.");
      return INIT_FAILED;
     }
   if(!GlobalVariableCheck(g_instance_lock)) GlobalVariableSet(g_instance_lock, 0.0);
   double lock_value = GlobalVariableGet(g_instance_lock);
   double now_epoch = (double)TimeGMT();
   if(lock_value > 0 && now_epoch - lock_value < 5)
     {
      Print("DemoPilotEA: instance lock already owned; only one chart may run the pilot.");
      return INIT_FAILED;
     }
   if(!GlobalVariableSetOnCondition(g_instance_lock, now_epoch, lock_value))
     {
      Print("DemoPilotEA: could not acquire single-instance lock.");
      return INIT_FAILED;
     }
   g_instance_owned = true;
   if(InpDailyLossLimitUSD <= 0 || InpDailyLossLimitUSD > 5.0 ||
      InpPerTradeRiskPct <= 0 || InpPerTradeRiskPct > 10)
     {
      Print("DemoPilotEA: risk parameters outside pilot limits.");
      return INIT_PARAMETERS_INCORRECT;
     }
   EventSetTimer(1);
   Print("DemoPilotEA: DEMO-only receiver loaded. Enabled=", InpDemoExecutionEnabled,
         " KillSwitch=", InpKillSwitchActive, ". No order unless both are explicitly set.");
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_instance_owned) GlobalVariableSet(g_instance_lock, 0.0);
  }

void OnTick() {}

void OnTimer()
  {
   if(g_instance_owned) GlobalVariableSet(g_instance_lock, (double)TimeGMT());
   IntentRow row;
   if(ReadIntent(row) && row.state == "PLAN") EvaluateAndSend(row);
  }

string FindIntentFromPosition(const ulong position_id)
  {
   if(!HistorySelectByPosition(position_id)) return "";
   int count = HistoryDealsTotal();
   for(int i = 0; i < count; i++)
     {
      ulong deal = HistoryDealGetTicket(i);
      if(deal == 0) continue;
      if((long)HistoryDealGetInteger(deal, DEAL_ENTRY) != DEAL_ENTRY_IN) continue;
      string comment = HistoryDealGetString(deal, DEAL_COMMENT);
      if(StringFind(comment, "MMP:") == 0) return StringSubstr(comment, 4);
     }
   return "";
  }

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0 || !HistoryDealSelect(trans.deal)) return;
   if((long)HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagicNumber) return;
   ulong position_id = (ulong)HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
   long entry_type = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   string event_type = (entry_type == DEAL_ENTRY_IN) ? "FILL_IN" :
                       (PositionSelectByTicket(trans.position) ? "FILL_OUT" : "CLOSED");
   string intent_id = entry_type == DEAL_ENTRY_IN
                      ? StringSubstr(HistoryDealGetString(trans.deal, DEAL_COMMENT), 4)
                      : FindIntentFromPosition(position_id);
   double profit = HistoryDealGetDouble(trans.deal, DEAL_PROFIT);
   double commission = HistoryDealGetDouble(trans.deal, DEAL_COMMISSION);
   double swap = HistoryDealGetDouble(trans.deal, DEAL_SWAP);
   Journal(event_type, intent_id, HistoryDealGetString(trans.deal, DEAL_SYMBOL), trans.deal,
           HistoryDealGetDouble(trans.deal, DEAL_VOLUME), HistoryDealGetDouble(trans.deal, DEAL_PRICE),
           profit, commission, swap, 0, (entry_type == DEAL_ENTRY_IN ? "ENTRY" : "EXIT"));
  }
