//+------------------------------------------------------------------+
//| Stage8MTFVisualizer.mq5                                          |
//| STAGE 8 - Multi-Timeframe Market Analyst (RESEARCH / VISUAL ONLY)|
//|                                                                  |
//| Membaca file bridge MQL5/Files/stage8_mtf_snapshot.txt yang       |
//| dihasilkan Python (analysis/stage8.py) lalu menggambar:           |
//|   - AOI per timeframe (H1/M15/M5/M1), warna berbeda per TF        |
//|   - Marker event: BOS/CHoCH/liquidity sweep/breakout/retest/...   |
//|   - Label swing HH/HL/LH/LL + trendline sederhana                 |
//|   - Level invalidasi                                              |
//|   - Panel ringkas 15 seksi                                        |
//|                                                                  |
//| TIDAK ADA order, tidak ada akses akun, tidak ada CTrade.          |
//| Indikator hanya membaca file teks dan menggambar objek chart.     |
//+------------------------------------------------------------------+
#property copyright   "Multi-Market Research Desk - Stage 8 (research only)"
#property version     "1.40"
#property description "Stage 8 MTF visualizer: AOI/struktur/state dari file bridge. Tanpa order."
#property indicator_chart_window
#property indicator_plots 0
#include <Canvas/Canvas.mqh>

//--- input ---------------------------------------------------------
input string InpBridgeFile      = "";       // kosong: pilih bridge sesuai simbol chart
input int    InpRefreshSeconds  = 30;      // interval reload file bridge
input bool   InpShowH1          = true;    // tampilkan layer H1
input bool   InpShowM15         = true;    // tampilkan layer M15
input bool   InpShowM5          = true;    // tampilkan layer M5
input bool   InpShowM1          = true;    // tampilkan layer M1
input bool   InpShowAOI         = true;    // gambar zona AOI
input bool   InpShowEvents      = true;    // gambar marker event struktur
input bool   InpShowSwings      = true;    // gambar label HH/HL/LH/LL
input bool   InpShowTrendlines  = true;    // gambar trendline dari swing
input bool   InpShowInvalidation= true;    // gambar level invalidasi
input bool   InpShowPanel       = true;    // panel ringkas 15 seksi
input int    InpPanelX          = 12;      // panel X
input int    InpPanelY          = 20;      // panel Y
input int    InpFontSize        = 8;       // ukuran font panel
input double InpMaxDistancePct  = 35.0;    // abaikan objek > X% dari harga (visibilitas)
input color  InpH1Color         = clrOrange;
input color  InpM15Color        = clrDodgerBlue;
input color  InpM5Color         = clrMediumSlateBlue;
input color  InpM1Color         = clrSilver;
input color  InpBullColor       = clrLime;
input color  InpBearColor       = clrTomato;
input color  InpPanelBg         = C'20,24,32';
input color  InpPanelFg         = clrWhiteSmoke;
input bool   InpCleanChart      = true;  // prioritize readable zones and hide minor annotations
input bool   InpPanelOnRight    = false; // place panel on right
input bool   InpPanelAtBottom   = true;  // place panel near bottom
input bool   InpShowAgenda      = true;  // show upcoming events from stage9_agenda.txt
input int    InpMaxVisibleZones = 6;     // maximum zones in clean mode
input int    InpZoneForwardBars = 120;   // extend mapped zones into visible future chart space
input double InpChartShiftPercent = 25.0;// reserve chart space so future zone extensions are visible
input bool   InpScalpZones       = true;  // S/R dari swing M15 broker
input bool   InpScalpCandles     = true;  // pola candle M1 tertutup
input bool   InpScalpSweeps      = true;  // sweep dan reclaim rentang M1
input bool   InpShowM5Watch      = true;  // highlight zona M5 yang dipilih review
input bool   InpShowReversalWatch = true;  // bukti reversal dan level referensi H1
enum ResearchPlanLayer
  {
   PLAN_LAYER_OFF,       // Sembunyikan garis rencana
   PLAN_LAYER_MTF,       // Rencana utama MTF
   PLAN_LAYER_SCALP_SNR  // Rencana scalp S/R BTCUSD
  };
input ResearchPlanLayer InpResearchPlanLayer = PLAN_LAYER_MTF;

//--- data ----------------------------------------------------------
struct ZoneRow
  {
   string            tf;
   string            id;
   string            type;
   string            bias;
   double            lower;
   double            upper;
   int               strength;
   string            status;
  };

struct EventRow
  {
   string            tf;
   string            event;
   string            dir;
   string            state;
   double            price;
   string            tsUtc;
   string            id;
  };

struct SwingRow
  {
   string            tf;
   string            label;
   double            price;
   string            pivotUtc;
   string            state;
  };

ZoneRow   g_zones[];
EventRow  g_events[];
SwingRow  g_swings[];
string    g_panelKeys[];
string    g_panelVals[];
string    g_symbol      = "?";
string    g_asofUtc     = "?";
string    g_dataStatus  = "?";
string    g_state       = "?";
string    g_prevState   = "?";
string    g_direction   = "?";
string    g_reason      = "";
string    g_invalidation= "";
double    g_invalidationPrice = 0.0;
string    g_lastError   = "";
long      g_lastMtime   = -1;
string    g_bridgeFile  = "";
string ResolveBridgeFile();
long   g_originalChartShift = 0;
double g_originalChartShiftSize = 10.0;
bool   g_chartShiftAdjusted = false;

#define S8_PREFIX "S8_"
#define SCALP_PREFIX "S8_SCALP_"
datetime g_scalpM1Open = 0;
bool g_scalpReady = false;
CCanvas g_watchCanvas;
string g_watchState = "";
string g_watchRendered = "";
string g_watchDirection = "";
double g_watchLow = 0.0, g_watchHigh = 0.0;
datetime g_watchFreshUntil = 0, g_watchExpires = 0, g_watchTriggerExpires = 0;
string g_planStatus = "", g_planRendered = "";
datetime g_planExpires = 0;
double g_planEntry = 0.0, g_planStop = 0.0, g_planTargets[3];
int g_reversalTier = 0;
datetime g_reversalFreshUntil = 0;
double g_reversalConfirm = 0.0, g_reversalBoundary = 0.0;
string g_reversalDirection = "", g_reversalEvidence = "", g_reversalRendered = "";

//+------------------------------------------------------------------+
//| Init / deinit                                                    |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_originalChartShift = ChartGetInteger(0, CHART_SHIFT);
   g_originalChartShiftSize = ChartGetDouble(0, CHART_SHIFT_SIZE);
   if(InpZoneForwardBars > 0 && InpChartShiftPercent > 0.0)
     {
      ChartSetInteger(0, CHART_SHIFT, true);
      ChartSetDouble(0, CHART_SHIFT_SIZE, MathMin(50.0, MathMax(10.0, InpChartShiftPercent)));
      g_chartShiftAdjusted = true;
     }
   g_bridgeFile = ResolveBridgeFile();
   if(!LoadBridge())
     {
      Print("Stage8: gagal memuat bridge (", g_lastError, "). Menunggu file ", g_bridgeFile);
     }
   RedrawAll();
   EventSetTimer(MathMax(5, InpRefreshSeconds));
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   g_watchCanvas.Destroy();
   DeleteStageObjects();
   Comment("");
   if(g_chartShiftAdjusted)
     {
      ChartSetDouble(0, CHART_SHIFT_SIZE, g_originalChartShiftSize);
      ChartSetInteger(0, CHART_SHIFT, g_originalChartShift);
     }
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
   RefreshScalpOverlay(false);
   return(rates_total);   // indikator visual, tidak menghitung buffer
  }

string g_agenda = "";
int g_panelLeft = 0;

string ResolveBridgeFile()
  {
   if(StringLen(InpBridgeFile) > 0)
      return InpBridgeFile;
   string symbol = _Symbol;
   StringToUpper(symbol);
   if(StringFind(symbol, "XAU") >= 0 || StringFind(symbol, "GOLD") >= 0)
      return "stage8_xau_snapshot.txt";
   return "stage8_mtf_snapshot.txt";
  }

void OnTimer()
  {
   string agenda = UpcomingAgenda();
   bool agendaChanged = agenda != g_agenda;
   g_agenda = agenda;
   long mtime = FileGetInteger(g_bridgeFile, FILE_MODIFY_DATE, false);
   if(mtime < 0 || mtime != g_lastMtime)
     {
      g_lastMtime = mtime;
      LoadBridge();
      RedrawAll();
      return;
     }
   if((agendaChanged && InpShowPanel) || (InpShowM5Watch && g_watchRendered != M5WatchState()) ||
      (InpResearchPlanLayer != PLAN_LAYER_OFF && g_planRendered != ResearchPlanState()) ||
      (InpShowReversalWatch && g_reversalRendered != ReversalWatchState()))
      RedrawAll();
   else if(!g_scalpReady)
      RefreshScalpOverlay(true);
  }

//+------------------------------------------------------------------+
//| Parsing file bridge                                              |
//+------------------------------------------------------------------+
void ResetData()
  {
   ArrayResize(g_zones, 0);
   ArrayResize(g_events, 0);
   ArrayResize(g_swings, 0);
   ArrayResize(g_panelKeys, 0);
   ArrayResize(g_panelVals, 0);
   g_watchState = "";
   g_watchDirection = "";
   g_watchLow = 0.0;
   g_watchHigh = 0.0;
   g_watchFreshUntil = 0;
   g_watchExpires = 0;
   g_watchTriggerExpires = 0;
   g_planStatus = "";
   g_planExpires = 0;
   g_planEntry = 0.0;
   g_planStop = 0.0;
   ArrayInitialize(g_planTargets, 0.0);
   g_reversalTier = 0;
   g_reversalFreshUntil = 0;
   g_reversalConfirm = 0.0;
   g_reversalBoundary = 0.0;
   g_reversalDirection = "";
   g_reversalEvidence = "";
   g_lastError = "";
  }

bool LoadBridge()
  {
   ResetData();
   int handle = FileOpen(g_bridgeFile, FILE_READ | FILE_TXT | FILE_ANSI, 0, CP_UTF8);
   if(handle == INVALID_HANDLE)
     {
      g_lastError = "FileOpen gagal (error " + IntegerToString(GetLastError()) + ")";
      return(false);
     }

   bool  seenHeader = false;
   string parts[];
   while(!FileIsEnding(handle))
     {
      string line = FileReadString(handle);
      if(StringLen(line) == 0)
         continue;
      if(!seenHeader)
        {
         if(StringFind(line, "STAGE8_SNAPSHOT") != 0)
           {
            FileClose(handle);
            ResetData();
            g_lastError = "header snapshot tidak dikenali";
            return(false);
           }
         seenHeader = true;
         continue;
        }

      int count = StringSplit(line, StringGetCharacter("|", 0), parts);
      if(count < 2)
         continue;
      string section = parts[0];

      if(section == "meta" && count >= 3)
        {
         if(parts[1] == "symbol")        g_symbol     = JoinFrom(parts, 2);
         else if(parts[1] == "asof_utc") g_asofUtc    = JoinFrom(parts, 2);
         else if(parts[1] == "data_status") g_dataStatus = JoinFrom(parts, 2);
        }
      else if(section == "state" && count >= 3)
        {
         if(parts[1] == "state")       g_state      = JoinFrom(parts, 2);
         else if(parts[1] == "prev_state") g_prevState = JoinFrom(parts, 2);
         else if(parts[1] == "direction")  g_direction = JoinFrom(parts, 2);
         else if(parts[1] == "reason")     g_reason    = JoinFrom(parts, 2);
        }
      else if(section == "watch_m5" && count == 8)
        {
         g_watchState = parts[1];
         g_watchDirection = parts[2];
         g_watchLow = StringToDouble(parts[3]);
         g_watchHigh = StringToDouble(parts[4]);
         g_watchFreshUntil = (datetime)StringToInteger(parts[5]);
         g_watchExpires = (datetime)StringToInteger(parts[6]);
         g_watchTriggerExpires = (datetime)StringToInteger(parts[7]);
        }
      else if(section == "plan_levels" && count == 9 &&
              ((InpResearchPlanLayer == PLAN_LAYER_MTF && parts[1] == "MTF") ||
               (InpResearchPlanLayer == PLAN_LAYER_SCALP_SNR && parts[1] == "SNR")))
        {
         g_planStatus = parts[2];
         g_planExpires = (datetime)StringToInteger(parts[3]);
         g_planEntry = StringToDouble(parts[4]);
         g_planStop = StringToDouble(parts[5]);
         for(int i = 0; i < 3; i++)
            g_planTargets[i] = StringToDouble(parts[6 + i]);
        }
      else if(section == "reversal_watch" && count == 7)
        {
         g_reversalTier = (int)StringToInteger(parts[1]);
         g_reversalDirection = parts[2];
         g_reversalConfirm = StringToDouble(parts[3]);
         g_reversalBoundary = StringToDouble(parts[4]);
         g_reversalFreshUntil = (datetime)StringToInteger(parts[5]);
         g_reversalEvidence = parts[6];
        }
      else if(section == "panel" && count >= 3)
        {
         int n = ArraySize(g_panelKeys);
         ArrayResize(g_panelKeys, n + 1);
         ArrayResize(g_panelVals, n + 1);
         g_panelKeys[n] = parts[1];
         g_panelVals[n] = JoinFrom(parts, 2);
         if(parts[1] == "Invalidation Price")
            g_invalidation = JoinFrom(parts, 2);
        }
      else if(section == "aoi" && count >= 11)
        {
         int n = ArraySize(g_zones);
         ArrayResize(g_zones, n + 1);
         g_zones[n].tf       = parts[1];
         g_zones[n].id       = parts[2];
         g_zones[n].type     = parts[3];
         g_zones[n].bias     = parts[4];
         g_zones[n].lower    = StringToDouble(parts[5]);
         g_zones[n].upper    = StringToDouble(parts[6]);
         g_zones[n].strength = (int)StringToInteger(parts[8]);
         g_zones[n].status   = parts[9];
        }
      else if(section == "event" && count >= 8)
        {
         int n = ArraySize(g_events);
         ArrayResize(g_events, n + 1);
         g_events[n].tf     = parts[1];
         g_events[n].event  = parts[2];
         g_events[n].dir    = parts[3];
         g_events[n].state  = parts[4];
         g_events[n].price  = StringToDouble(parts[5]);
         g_events[n].tsUtc  = parts[6];
         g_events[n].id     = parts[7];
        }
      else if(section == "swing" && count >= 6)
        {
         int n = ArraySize(g_swings);
         ArrayResize(g_swings, n + 1);
         g_swings[n].tf       = parts[1];
         g_swings[n].label    = parts[2];
         g_swings[n].price    = StringToDouble(parts[3]);
         g_swings[n].pivotUtc = parts[4];
         g_swings[n].state    = parts[6];
        }
      else if(section == "opp" && parts[1] == "invalidation_price" && count >= 3)
        {
         g_invalidationPrice = StringToDouble(JoinFrom(parts, 2));
        }
     }
   FileClose(handle);

   if(!seenHeader)
     {
      ResetData();
      g_lastError = "file kosong";
      return(false);
     }
   if(g_invalidationPrice <= 0.0)
      g_invalidationPrice = StringToDouble(g_invalidation);
   return(true);
  }

string JoinFrom(const string &parts[], const int start)
  {
   string out = "";
   for(int i = start; i < ArraySize(parts); i++)
     {
      if(i > start)
         out += "|";
      out += parts[i];
     }
   return(out);
  }

//+------------------------------------------------------------------+
//| Util                                                             |
//+------------------------------------------------------------------+
int ServerToUtcOffset()
  {
   return((int)(TimeTradeServer() - TimeGMT()));
  }

datetime IsoToServerTime(const string iso)
  {
   string s = iso;
   int tpos = StringFind(s, "T");
   if(tpos > 0)
      s = StringSubstr(s, 0, tpos) + " " + StringSubstr(s, tpos + 1);
   int plus = StringFind(s, "+");
   if(plus > 0)
      s = StringSubstr(s, 0, plus);
   else
     {
      int minus = StringFind(s, "-", 11);
      if(minus > 10)
         s = StringSubstr(s, 0, minus);
     }
   StringReplace(s, "-", ".");
   datetime utc = StringToTime(s);
   if(utc <= 0)
      return(0);
   return(utc + ServerToUtcOffset());
  }

color TfColor(const string tf)
  {
   if(tf == "1h")  return(InpH1Color);
   if(tf == "15m") return(InpM15Color);
   if(tf == "5m")  return(InpM5Color);
   return(InpM1Color);
  }

bool TfEnabled(const string tf)
  {
   if(tf == "1h")  return(InpShowH1);
   if(tf == "15m") return(InpShowM15);
   if(tf == "5m")  return(InpShowM5);
   if(tf == "1m")  return(InpShowM1);
   return(false);
  }

double ReferencePrice()
  {
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(bid > 0.0)
      return(bid);
   return(iClose(_Symbol, PERIOD_CURRENT, 0));
  }

bool WithinDistance(const double price)
  {
   double ref = ReferencePrice();
   if(ref <= 0.0 || InpMaxDistancePct <= 0.0)
      return(true);
   return(MathAbs(price - ref) / ref * 100.0 <= InpMaxDistancePct);
  }

bool CreateObj(const string name, const ENUM_OBJECT type)
  {
   if(ObjectFind(0, name) >= 0)
      ObjectDelete(0, name);
   return(ObjectCreate(0, name, type, 0, 0, 0));
  }

void StyleObj(const string name)
  {
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, name, OBJPROP_BACK, false);
  }

void DeleteStageObjects()
  {
   for(int i = ObjectsTotal(0, -1) - 1; i >= 0; i--)
     {
      string name = ObjectName(0, i);
      if(StringFind(name, S8_PREFIX) == 0)
         ObjectDelete(0, name);
     }
  }

//+------------------------------------------------------------------+
//| Gambar                                                           |
//+------------------------------------------------------------------+
void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
  {
   if(id == CHARTEVENT_CHART_CHANGE)
      RedrawAll();
  }

void RedrawAll()
  {
   g_watchCanvas.Destroy();
   DeleteStageObjects();
   if(!InpShowPanel || g_lastError != "")
      ChartComment();
   else
      Comment("");

   if(InpShowAOI)
      DrawZones();
   if(InpShowEvents)
      DrawEvents();
   if(InpShowSwings && !InpCleanChart)
      DrawSwings();
   if(InpShowTrendlines && !InpCleanChart)
      DrawTrendlines();
   if(InpShowInvalidation && g_invalidationPrice > 0.0)
      DrawInvalidation();
   RefreshScalpOverlay(true);
   if(InpShowM5Watch)
      DrawM5Watch();
   if(InpResearchPlanLayer != PLAN_LAYER_OFF)
      DrawResearchPlan();
   if(InpShowReversalWatch)
      DrawReversalWatch();
   if(InpShowPanel)
      DrawPanel();

   ChartRedraw();
  }

string HumanDataStatus(const string value)
  {
   if(value == "OK") return "data segar";
   if(value == "PARTIAL") return "data belum lengkap";
   if(value == "STALE") return "data lama";
   if(value == "MISSING") return "data tidak tersedia";
   return value;
  }

string HumanPanelLabel(const string key)
  {
   if(key == "H1 Bias") return "Arah besar H1";
   if(key == "M15 Structure") return "Struktur M15";
   if(key == "M5 Setup") return "Setup M5";
   if(key == "M1 Trigger") return "Pemicu M1";
   if(key == "Market State") return "Kondisi pasar";
   if(key == "Current AOI") return "Zona harga";
   if(key == "Potential Direction") return "Arah indikatif";
   if(key == "Setup Type") return "Jenis setup";
   if(key == "Confirmation Status") return "Konfirmasi";
   if(key == "Risk/Reward") return "R:R proyeksi";
   if(key == "Countertrend Risk") return "Risiko lawan arah";
   if(key == "HTF/LTF Conflict") return "Konflik timeframe";
   if(key == "Invalidation Price") return "Batas pembatalan";
   if(key == "Supporting Reasons") return "Dasar analisis";
   if(key == "Warning Reasons") return "Peringatan";
   if(key == "M1 Microstructure") return "Pola mikro M1";
   if(key == "M1 Signs / 60") return "Tanda / 60 candle";
   return key;
  }

string HumanZoneType(const string value)
  {
   string text = value;
   StringReplace(text, "SUPPORT", "Dukungan");
   StringReplace(text, "RESISTANCE", "Hambatan");
   StringReplace(text, "DEMAND", "Permintaan");
   StringReplace(text, "SUPPLY", "Penawaran");
   return text;
  }

string HumanValue(const string value)
  {
   string text = value;
   StringReplace(text, "BREAKOUT BULLISH", "Tembus ke atas");
   StringReplace(text, "BREAKOUT BEARISH", "Tembus ke bawah");
   StringReplace(text, "TRENDING UP", "Tren naik");
   StringReplace(text, "TRENDING DOWN", "Tren turun");
   StringReplace(text, "UNCONFIRMED", "Belum terkonfirmasi");
   StringReplace(text, "CONFIRMED", "Terkonfirmasi");
   StringReplace(text, "BULLISH", "Arah naik");
   StringReplace(text, "BEARISH", "Arah turun");
   StringReplace(text, "SUPPORT", "Dukungan");
   StringReplace(text, "RESISTANCE", "Hambatan");
   StringReplace(text, "PENDING", "Menunggu");
   StringReplace(text, "INVALIDATED", "Batal");
   StringReplace(text, "NONE", "Belum ada");
   if(text == "UP") return "NAIK";
   if(text == "DOWN") return "TURUN";
   if(text == "HIGH") return "TINGGI";
   if(text == "MEDIUM") return "SEDANG";
   if(text == "LOW") return "RENDAH";
   if(text == "YES") return "YA";
   if(text == "NO") return "TIDAK";
   if(text == "N/A") return "Belum tersedia";
   return text;
  }

string HumanPanelValue(const string key, const string value)
  {
   if(key == "Risk/Reward")
     {
      string setup = "";
      string confirmation = "";
      for(int i = 0; i < ArraySize(g_panelKeys); i++)
        {
         if(g_panelKeys[i] == "Setup Type") setup = g_panelVals[i];
         if(g_panelKeys[i] == "Confirmation Status") confirmation = g_panelVals[i];
        }
      if(setup == "NONE" || confirmation != "CONFIRMED")
         return "Belum dinilai (setup belum sah)";
     }
   string text = HumanValue(value);
   if(key == "M15 Structure" || key == "M5 Setup" || key == "M1 Trigger")
      StringReplace(text, "BOS", "Patah struktur");
   return text;
  }

color PanelRowColor(const string key, const string rawValue)
  {
   if(key == "Countertrend Risk")
     {
      if(rawValue == "HIGH")   return InpBearColor;
      if(rawValue == "MEDIUM") return clrGold;
      if(rawValue == "LOW")    return InpBullColor;
     }
   if(key == "HTF/LTF Conflict")
     {
      if(rawValue == "YES") return InpBearColor;
      if(rawValue == "NO")  return InpBullColor;
     }
   if(key == "Confirmation Status")
     {
      if(rawValue == "CONFIRMED")   return InpBullColor;
      if(rawValue == "UNCONFIRMED") return clrGold;
      if(rawValue == "FAILED")      return InpBearColor;
     }
   if(key == "Risk/Reward")
     {
      string setup = "";
      string confirmation = "";
      for(int i = 0; i < ArraySize(g_panelKeys); i++)
        {
         if(g_panelKeys[i] == "Setup Type") setup = g_panelVals[i];
         if(g_panelKeys[i] == "Confirmation Status") confirmation = g_panelVals[i];
        }
      if(setup == "NONE" || confirmation != "CONFIRMED" || rawValue == "N/A")
         return clrSilver;
      double rr = StringToDouble(rawValue);
      if(rr >= 1.5) return InpBullColor;
      if(rr >= 1.0) return clrGold;
      return InpBearColor;
     }
   if(key == "Market State")
     {
      if(StringFind(rawValue, "WEAKEN") >= 0 || StringFind(rawValue, "TRANSITION") >= 0
         || StringFind(rawValue, "RANGE") >= 0)
         return clrGold;
     }
   if(key == "H1 Bias" || key == "Potential Direction" || key == "Market State"
      || key == "M15 Structure" || key == "M5 Setup" || key == "M1 Trigger")
     {
      if(StringFind(rawValue, "BULLISH") >= 0 || StringFind(rawValue, "UP") >= 0)
         return InpBullColor;
      if(StringFind(rawValue, "BEARISH") >= 0 || StringFind(rawValue, "DOWN") >= 0
         || StringFind(rawValue, "FAILED") >= 0)
         return InpBearColor;
      if(key == "M15 Structure" || key == "M5 Setup" || key == "M1 Trigger")
        {
         if(StringFind(rawValue, "CONFIRMED") >= 0) return InpBullColor;
         if(StringFind(rawValue, "PENDING") >= 0 || rawValue == "NONE") return clrGold;
        }
     }
   return InpPanelFg;
  }

color PanelDataStatusColor(const string status)
  {
   if(status == "OK") return InpBullColor;
   if(status == "PARTIAL") return clrGold;
   if(status == "STALE" || status == "MISSING") return InpBearColor;
   return clrSilver;
  }

string PanelMeaning()
  {
   string setup = "";
   string confirm = "";
   string conflict = "";
   string risk = "";
   for(int i = 0; i < ArraySize(g_panelKeys); i++)
     {
      if(g_panelKeys[i] == "Setup Type") setup = g_panelVals[i];
      if(g_panelKeys[i] == "Confirmation Status") confirm = g_panelVals[i];
      if(g_panelKeys[i] == "HTF/LTF Conflict") conflict = g_panelVals[i];
      if(g_panelKeys[i] == "Countertrend Risk") risk = g_panelVals[i];
     }
   if(setup == "NONE") return "Belum ada pola setup yang dikenali.";
   if(confirm == "UNCONFIRMED") return "Setup belum sah; tunggu pemicu candle tertutup.";
   if(conflict == "YES" || risk == "HIGH")
      return "Timeframe berlawanan atau risiko tinggi; perlu ditinjau hati-hati.";
   if(confirm == "CONFIRMED") return "Setup terkonfirmasi; cek zona dan batas pembatalan.";
   return "Belum ada konfirmasi lengkap pada data ini.";
  }

void ChartComment()
  {
   string head = "ANALISA MULTI-TIMEFRAME (RISET SAJA · ORDER OFF)";
   string body = StringFormat("%s | data sampai %s | %s\nKondisi: %s (sebelumnya %s) | bias %s\nDasar: %s",
                              g_symbol, g_asofUtc, HumanDataStatus(g_dataStatus),
                              HumanPanelValue("Market State", g_state),
                              HumanPanelValue("Market State", g_prevState),
                              HumanPanelValue("Potential Direction", g_direction), g_reason);
   if(g_lastError != "")
      body = "Bridge belum terbaca: " + g_lastError;
   Comment(head + "\n" + body);
  }

bool BridgeMatchesChart()
  {
   string expected = g_symbol;
   StringToUpper(expected);
   StringReplace(expected, "/", "");
   string chartSymbol = _Symbol;
   StringToUpper(chartSymbol);
   return expected == chartSymbol;
  }

string M5WatchState()
  {
   if(g_watchState == "" || g_lastError != "")
      return "NO_DATA";
   if(!BridgeMatchesChart())
      return "SYMBOL_MISMATCH";
   datetime now = TimeGMT();
   if(now >= g_watchFreshUntil)
      return "STALE";
   if(g_watchExpires > 0 && now >= g_watchExpires)
      return "EXPIRED";
   if(g_watchState == "CANDIDATE" && g_watchTriggerExpires > 0 && now >= g_watchTriggerExpires)
      return "WAIT_M1";
   return g_watchState;
  }

string ResearchPlanState()
  {
   if(g_lastError != "" || g_planStatus == "")
      return "NO_DATA";
   if(!BridgeMatchesChart())
      return "SYMBOL_MISMATCH";
   if(g_planStatus != "READY")
      return g_planStatus;
   if(TimeGMT() >= g_planExpires)
      return "EXPIRED";
   if(InpResearchPlanLayer == PLAN_LAYER_MTF && M5WatchState() != "CANDIDATE")
      return M5WatchState();
   bool buy = g_planStop < g_planEntry;
   if(g_planEntry <= 0.0 || g_planStop <= 0.0 || g_planEntry == g_planStop ||
      g_planTargets[0] <= 0.0)
      return "NO_PLAN";
   double previous = g_planEntry;
   for(int i = 0; i < 3 && g_planTargets[i] > 0.0; i++)
     {
      if((buy && g_planTargets[i] <= previous) || (!buy && g_planTargets[i] >= previous))
         return "NO_PLAN";
      previous = g_planTargets[i];
     }
   return "READY";
  }

string ResearchPlanLabel(const string state)
  {
   if(state == "READY") return "Entry / SL / TP referensi";
   if(state == "NO_CANDIDATE" || state == "WAIT") return "Menunggu kandidat";
   if(state == "PROFILE") return "Profil broker belum valid";
   if(state == "COST" || state == "COST_WAIT") return "Biaya belum terverifikasi";
   if(state == "MIN_VOLUME_EXCEEDS_RISK_OR_MARGIN") return "Lot minimum melebihi risiko atau margin";
   if(state == "NO_STRUCTURAL_TARGET") return "Target struktur belum tersedia";
   if(state == "NET_RR_BELOW_ONE_AT_FIRST_TARGET") return "R:R bersih TP1 di bawah 1";
   if(state == "BROKER_STOP_DISTANCE" || state == "BROKER_TARGET_DISTANCE") return "Level terlalu dekat untuk broker";
   if(state == "FILTERED") return "Rencana tidak lolos filter";
   if(state == "DATA_WAIT") return "Data candle belum cukup";
   if(state == "EXPIRED") return "Rencana kedaluwarsa";
   if(state == "NO_DATA") return InpResearchPlanLayer == PLAN_LAYER_SCALP_SNR && _Symbol != "BTCUSD" ?
                                 "Scalp S/R tersedia untuk BTCUSD" : "Menunggu data rencana";
   if(state == "WAIT_M1" || state == "STALE" || state == "SYMBOL_MISMATCH") return M5WatchLabel(state);
   return "Belum ada rencana yang valid";
  }

void DrawResearchLevel(const string tag, const double level, const datetime start,
                       const datetime end, const color tint, string context = "")
  {
   string id = S8_PREFIX + "PLAN_" + tag;
   string text = tag + " " + DoubleToString(level, _Digits);
   string mtfSource = g_symbol == "BTC/USD" ? "BTC/USD Kraken spot" : "XAU/USD broker MT5";
   if(context == "")
      context = "Rencana riset " + (InpResearchPlanLayer == PLAN_LAYER_MTF ? mtfSource : "S/R BTCUSD broker MT5");
   string tooltip = text + " | " + context;
   if(ObjectCreate(0, id, OBJ_TREND, 0, start, level, end, level))
     {
      StyleObj(id);
      ObjectSetInteger(0, id, OBJPROP_RAY_RIGHT, false);
      ObjectSetInteger(0, id, OBJPROP_RAY_LEFT, false);
      ObjectSetInteger(0, id, OBJPROP_COLOR, tint);
      ObjectSetInteger(0, id, OBJPROP_STYLE, STYLE_DASH);
      ObjectSetString(0, id, OBJPROP_TOOLTIP, tooltip);
     }
   string label = id + "_TEXT";
   if(ObjectCreate(0, label, OBJ_TEXT, 0, end, level))
     {
      StyleObj(label);
      ObjectSetInteger(0, label, OBJPROP_ANCHOR, ANCHOR_RIGHT_LOWER);
      ObjectSetInteger(0, label, OBJPROP_COLOR, tint);
      ObjectSetInteger(0, label, OBJPROP_FONTSIZE, MathMax(9, InpFontSize));
      ObjectSetString(0, label, OBJPROP_TEXT, text);
      ObjectSetString(0, label, OBJPROP_TOOLTIP, tooltip);
     }
  }

void DrawResearchPlan()
  {
   g_planRendered = ResearchPlanState();
   if(g_planRendered != "READY")
      return;
   datetime nowBar = iTime(_Symbol, _Period, 0);
   if(nowBar <= 0)
      return;
   datetime start = nowBar - 12 * PeriodSeconds(_Period);
   datetime end = nowBar + 6 * PeriodSeconds(_Period);
   DrawResearchLevel("Entry ref.", g_planEntry, start, end, clrDeepSkyBlue);
   DrawResearchLevel("SL", g_planStop, start, end, clrTomato);
   for(int i = 0; i < 3 && g_planTargets[i] > 0.0; i++)
      DrawResearchLevel("TP" + IntegerToString(i + 1), g_planTargets[i], start, end, clrMediumSeaGreen);
  }

string ReversalWatchState()
  {
   if(g_lastError != "" || g_reversalFreshUntil == 0 || !BridgeMatchesChart())
      return "NO_DATA";
   if(TimeGMT() >= g_reversalFreshUntil)
      return "STALE";
   if(g_reversalTier >= 4) return "HTF";
   if(g_reversalTier == 3) return "STRUCTURAL";
   if(g_reversalTier == 2) return "WATCH";
   if(g_reversalTier == 1) return "EARLY";
   return "NONE";
  }

string ReversalWatchLabel(const string state)
  {
   if(state == "NO_DATA") return "Menunggu data";
   if(state == "STALE") return "Data kedaluwarsa";
   if(state == "NONE") return "Belum ada tanda";
   string direction = g_reversalDirection == "UP" ? "naik" : "turun";
   if(state == "EARLY") return "Tanda dini " + direction;
   if(state == "WATCH") return "Pantau " + direction + " · tunggu struktur";
   if(state == "STRUCTURAL") return "Struktur beralih " + direction;
   return "Reversal H1 " + direction + " terkonfirmasi";
  }

void DrawReversalWatch()
  {
   g_reversalRendered = ReversalWatchState();
   if(g_reversalRendered != "WATCH" && g_reversalRendered != "STRUCTURAL" && g_reversalRendered != "HTF")
      return;
   if(InpResearchPlanLayer != PLAN_LAYER_OFF && ResearchPlanState() == "READY")
      return; // Utamakan garis Entry/SL/TP saat rencana tersedia.
   int seconds = PeriodSeconds(_Period);
   datetime bar = iTime(_Symbol, _Period, 0);
   if(bar <= 0) return;
   datetime start = bar - 18 * seconds;
   datetime end = bar + 5 * seconds;
   if(g_reversalConfirm > 0.0 && WithinDistance(g_reversalConfirm))
      DrawResearchLevel(g_reversalRendered == "WATCH" ? "Konfirmasi H1" : "Struktur H1 berikutnya",
                        g_reversalConfirm, start, end, clrOrange,
                        "Referensi swing H1 terkonfirmasi. Perhatikan close candle.");
   if(g_reversalBoundary > 0.0 && WithinDistance(g_reversalBoundary))
      DrawResearchLevel("Batas pantau H1", g_reversalBoundary, start, end, clrCrimson,
                        "Swing pelindung tesis reversal. Level observasi, bukan SL rencana.");
  }

string M5WatchLabel(const string state)
  {
   if(state == "CANCELLED") return "Setup batal · jangan entry";
   if(state == "WAIT_M5") return "Menunggu setup M5";
   if(state == "WAIT_M1") return "Menunggu konfirmasi M1";
   if(state == "WAIT_PRICE") return "Menunggu harga masuk zona";
   if(state == "CANDIDATE") return "Kandidat riset";
   if(state == "EXPIRED") return "Setup kedaluwarsa";
   if(state == "STALE") return "Menunggu data segar";
   if(state == "SYMBOL_MISMATCH") return "Simbol bridge berbeda";
   if(state == "NO_DATA") return "Menunggu data review";
   return "Tidak ada zona aktif";
  }

color M5WatchColor(const string state)
  {
   if(state == "CANCELLED") return InpBearColor;
   if(state == "WAIT_M1") return clrGold;
   if(state == "CANDIDATE") return clrMediumSeaGreen;
   if(state == "STALE" || state == "EXPIRED") return clrKhaki;
   return clrLightSkyBlue;
  }

void DrawM5Watch()
  {
   g_watchRendered = M5WatchState();
   string state = g_watchRendered;
   if(state != "WAIT_M1" && state != "CANDIDATE" && state != "WAIT_M5" &&
      state != "WAIT_PRICE" && state != "CANCELLED")
      return;
   color tint = M5WatchColor(state);
   if(g_watchLow <= 0.0 || g_watchHigh <= g_watchLow || PeriodSeconds(_Period) > PeriodSeconds(PERIOD_M15))
      return;

   datetime current = iTime(_Symbol, _Period, 0);
   if(current <= 0)
      return;
   int seconds = PeriodSeconds(_Period);
   datetime left = current - seconds * 24;
   datetime right = current + seconds * 6;
   string label = "M5 " + (g_watchDirection == "UP" ? "BUY" : "SELL") + " | " + M5WatchLabel(state);
   string source = g_symbol == "BTC/USD" ? "Kraken spot" : "broker MT5";
   string tip = "Zona review M5 (" + source + "): " + DoubleToString(g_watchLow, _Digits) +
                " - " + DoubleToString(g_watchHigh, _Digits) + "\n" + M5WatchLabel(state);

   string outline = S8_PREFIX + "WATCH_OUTLINE";
   if(ObjectCreate(0, outline, OBJ_RECTANGLE, 0, left, g_watchHigh, right, g_watchLow))
     {
      StyleObj(outline);
      ObjectSetInteger(0, outline, OBJPROP_COLOR, tint);
      ObjectSetInteger(0, outline, OBJPROP_FILL, false);
      ObjectSetString(0, outline, OBJPROP_TOOLTIP, tip);
     }
   string name = S8_PREFIX + "WATCH_LABEL";
   if(ObjectCreate(0, name, OBJ_TEXT, 0, current, g_watchHigh))
     {
      StyleObj(name);
      ObjectSetInteger(0, name, OBJPROP_COLOR, tint);
      ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_RIGHT_LOWER);
      ObjectSetInteger(0, name, OBJPROP_FONTSIZE, MathMax(9, InpFontSize));
      ObjectSetString(0, name, OBJPROP_TEXT, label);
      ObjectSetString(0, name, OBJPROP_TOOLTIP, tip);
     }

   int x1, y1, x2, y2;
   if(!ChartTimePriceToXY(0, 0, left, g_watchHigh, x1, y1) ||
      !ChartTimePriceToXY(0, 0, right, g_watchLow, x2, y2))
      return;
   x1 = MathMax(0, x1);
   y1 = MathMax(0, y1);
   x2 = MathMin((int)ChartGetInteger(0, CHART_WIDTH_IN_PIXELS) - 1, x2);
   y2 = MathMin((int)ChartGetInteger(0, CHART_HEIGHT_IN_PIXELS, 0) - 1, y2);
   if(x2 <= x1 || y2 <= y1)
      return;
   string canvas = S8_PREFIX + "WATCH_FILL";
   if(g_watchCanvas.CreateBitmapLabel(canvas, x1, y1, x2 - x1, y2 - y1, COLOR_FORMAT_ARGB_NORMALIZE))
     {
      StyleObj(canvas);
      ObjectSetInteger(0, canvas, OBJPROP_BACK, true);
      ObjectSetString(0, canvas, OBJPROP_TOOLTIP, "\n");
      g_watchCanvas.Erase(ColorToARGB(tint, 48));
      g_watchCanvas.Update(false);
     }
  }

void DrawZones()
  {
   int    count = ArraySize(g_zones);
   double ref   = ReferencePrice();
   int usedTop[], usedBottom[];
   int barSeconds = MathMax(1, PeriodSeconds(PERIOD_CURRENT));
   datetime currentBar = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(currentBar <= 0)
      currentBar = TimeCurrent();
   datetime t1 = currentBar - barSeconds * 400;
   datetime t2 = currentBar + barSeconds * MathMax(1, InpZoneForwardBars);
   datetime probe = currentBar;
   int chartHeight = (int)ChartGetInteger(0, CHART_HEIGHT_IN_PIXELS);
   for(int i = 0; i < count; i++)
     {
      if(InpCleanChart && ArraySize(usedTop) >= MathMax(1, InpMaxVisibleZones))
         break;
      if(!TfEnabled(g_zones[i].tf))
         continue;
      double mid = (g_zones[i].lower + g_zones[i].upper) / 2.0;
      if(!WithinDistance(mid))
         continue;
      if(ref > 0.0 && (g_zones[i].upper - g_zones[i].lower) / ref > 0.25)
         continue;   // zona terlalu lebar untuk digambar rapi

      if(InpCleanChart)
        {
         int x, top, bottom;
         if(!ChartTimePriceToXY(0, 0, probe, g_zones[i].upper, x, top) ||
            !ChartTimePriceToXY(0, 0, probe, g_zones[i].lower, x, bottom) ||
            bottom < 0 || top >= chartHeight)
            continue;
         int visible = ArraySize(usedTop);
         bool crowded = false;
         for(int j = 0; j < visible; j++)
            if(top < usedBottom[j] + 18 && bottom > usedTop[j] - 18)
              {
               crowded = true;
               break;
              }
         if(crowded)
            continue;
         ArrayResize(usedTop, visible + 1);
         ArrayResize(usedBottom, visible + 1);
         usedTop[visible] = top;
         usedBottom[visible] = bottom;
        }

      string name = S8_PREFIX + "AOI_" + g_zones[i].id;
      if(!CreateObj(name, OBJ_RECTANGLE))
         continue;

      ObjectSetInteger(0, name, OBJPROP_TIME, 0, t1);
      ObjectSetInteger(0, name, OBJPROP_TIME, 1, t2);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, g_zones[i].upper);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 1, g_zones[i].lower);
      ObjectSetInteger(0, name, OBJPROP_COLOR, TfColor(g_zones[i].tf));
      ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DOT);
      ObjectSetInteger(0, name, OBJPROP_WIDTH, g_zones[i].strength >= 80 ? 2 : 1);
      ObjectSetInteger(0, name, OBJPROP_FILL, false);
      ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
      StyleObj(name);

      string label = S8_PREFIX + "AOITXT_" + g_zones[i].id;
      ObjectSetString(0, name, OBJPROP_TOOLTIP,
                      StringFormat("Zona %s · %s · %s", g_zones[i].tf,
                                   HumanZoneType(g_zones[i].type), HumanValue(g_zones[i].status)));
      if(!InpCleanChart && CreateObj(label, OBJ_TEXT))
        {
         ObjectSetInteger(0, label, OBJPROP_TIME, 0, t2);
         ObjectSetDouble(0, label, OBJPROP_PRICE, 0, g_zones[i].upper);
         ObjectSetString(0, label, OBJPROP_TEXT,
                         StringFormat("Zona %s · %s · %s", g_zones[i].tf,
                                      HumanZoneType(g_zones[i].type), HumanValue(g_zones[i].status)));
         ObjectSetInteger(0, label, OBJPROP_COLOR, TfColor(g_zones[i].tf));
         ObjectSetInteger(0, label, OBJPROP_FONTSIZE, MathMax(7, InpFontSize - 1));
         ObjectSetInteger(0, label, OBJPROP_ANCHOR, ANCHOR_LEFT_LOWER);
         StyleObj(label);
        }
     }
  }

struct ScalpPivot
  {
   double price;
   int bar;
  };

struct ScalpZone
  {
   double center;
   int touches;
   int firstBar;
   int lastBar;
  };

void ScalpText(const string id, const datetime when, const double price, const string label,
               const string tooltip, const color tint, const ENUM_ANCHOR_POINT anchor)
  {
   string name = SCALP_PREFIX + id;
   if(!ObjectCreate(0, name, OBJ_TEXT, 0, when, price))
      return;
   StyleObj(name);
   ObjectSetString(0, name, OBJPROP_TEXT, label);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
   ObjectSetInteger(0, name, OBJPROP_COLOR, tint);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, MathMax(8, InpFontSize));
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, anchor);
  }

void DrawScalpZones(const MqlRates &bars[], const int count, const bool support)
  {
   double meanRange = 0.0;
   int rangeBars = MathMin(14, count);
   for(int i = count - rangeBars; i < count; i++)
      meanRange += bars[i].high - bars[i].low;
   meanRange /= rangeBars;
   if(meanRange <= 0)
      return;

   ScalpPivot pivots[];
   for(int i = 2; i < count - 2; i++)
     {
      double level = support ? bars[i].low : bars[i].high;
      bool swing = true;
      for(int j = i - 2; j <= i + 2; j++)
         if((support && bars[j].low < level) || (!support && bars[j].high > level))
            swing = false;
      if(!swing)
         continue;
      int index = ArraySize(pivots);
      ArrayResize(pivots, index + 1);
      while(index > 0 && pivots[index - 1].price > level)
        {
         pivots[index] = pivots[index - 1];
         index--;
        }
      pivots[index].price = level;
      pivots[index].bar = i;
     }

   ScalpZone zones[];
   for(int i = 0; i < ArraySize(pivots); i++)
     {
      int size = ArraySize(zones), z = 0;
      while(z < size && MathAbs(pivots[i].price - zones[z].center) > 0.25 * meanRange)
         z++;
      if(z == size)
        {
         ArrayResize(zones, size + 1);
         zones[z].center = pivots[i].price;
         zones[z].touches = 1;
         zones[z].firstBar = pivots[i].bar;
         zones[z].lastBar = pivots[i].bar;
        }
      else
        {
         int touches = zones[z].touches;
         zones[z].center = (zones[z].center * touches + pivots[i].price) / (touches + 1);
         zones[z].touches++;
         zones[z].firstBar = MathMin(zones[z].firstBar, pivots[i].bar);
         zones[z].lastBar = MathMax(zones[z].lastBar, pivots[i].bar);
        }
     }

   double ref = ReferencePrice();
   if(ref <= 0.0)
      ref = bars[count - 1].close;
   double distances[];
   ArrayResize(distances, ArraySize(zones));
   for(int z = 0; z < ArraySize(zones); z++)
     {
      double boundary = zones[z].center + (support ? -0.2 : 0.2) * meanRange;
      bool active = WithinDistance(zones[z].center);
      for(int j = zones[z].lastBar + 1; active && j < count; j++)
         if(support ? bars[j].close < boundary : bars[j].close > boundary)
            active = false;
      distances[z] = active ? MathAbs(zones[z].center - ref) : DBL_MAX;
     }

   string label = support ? "S M15" : "R M15";
   color tint = support ? clrMediumTurquoise : clrLightSalmon;
   datetime until = g_scalpM1Open + PeriodSeconds(_Period) * MathMax(2, InpZoneForwardBars);
   for(int shown = 0; shown < 2 && ArraySize(distances) > 0; shown++)
     {
      int z = ArrayMinimum(distances);
      if(distances[z] == DBL_MAX)
         break;
      distances[z] = DBL_MAX;
      double low = zones[z].center - 0.1 * meanRange;
      double high = zones[z].center + 0.1 * meanRange;
      string id = (support ? "S_" : "R_") + IntegerToString(shown);
      string name = SCALP_PREFIX + id;
      string tooltip = StringFormat("%s scalping | %s–%s | %d pivot",
                                    support ? "Support M15" : "Resistance M15",
                                    DoubleToString(low, _Digits), DoubleToString(high, _Digits), zones[z].touches);
      // Two later closed M15 bars are needed before the first pivot is known.
      datetime since = bars[zones[z].firstBar + 2].time + PeriodSeconds(PERIOD_M15);
      if(!ObjectCreate(0, name, OBJ_RECTANGLE, 0, since, high, until, low))
         continue;
      StyleObj(name);
      ObjectSetInteger(0, name, OBJPROP_COLOR, tint);
      ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASH);
      ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
      ScalpText(id + "_TEXT", g_scalpM1Open + PeriodSeconds(_Period), high, label, tooltip,
                tint, ANCHOR_LEFT_LOWER);
     }
  }

string ScalpCandle(const MqlRates &previous, const MqlRates &bar, int &direction)
  {
   direction = 0;
   double range = bar.high - bar.low;
   if(range <= 0.0)
      return "";
   bool up = bar.close > bar.open, down = bar.close < bar.open;
   double body = MathAbs(bar.close - bar.open);
   double previousRange = previous.high - previous.low;
   bool previousDoji = previousRange > 0.0 &&
                       MathAbs(previous.close - previous.open) <= 0.12 * previousRange;
   if(previousDoji && up && bar.close > previous.high)
     { direction = 1; return "Doji + UP"; }
   if(previousDoji && down && bar.close < previous.low)
     { direction = -1; return "Doji + DOWN"; }
   double upper = bar.high - MathMax(bar.open, bar.close);
   double lower = MathMin(bar.open, bar.close) - bar.low;
   if(up && previous.close < previous.open && bar.open <= previous.close && bar.close >= previous.open)
     { direction = 1; return "Bull Engulf"; }
   if(up && lower >= 2.0 * body && upper <= body && bar.close >= bar.low + 0.65 * range)
     { direction = 1; return "Hammer"; }
   if(down && previous.close > previous.open && bar.open >= previous.close && bar.close <= previous.open)
     { direction = -1; return "Bear Engulf"; }
   if(down && upper >= 2.0 * body && lower <= body && bar.close <= bar.low + 0.35 * range)
     { direction = -1; return "Shooting Star"; }
   return body <= 0.12 * range ? "Doji" : "";
  }

void DrawScalpM1(const MqlRates &bars[], const int count)
  {
   int candleCount = 0, sweepCount = 0;
   // Newest first, with a bounded display so the original chart stays readable.
   for(int i = count - 1; i >= MathMax(1, count - 60); i--)
     {
      if(bars[i].time - bars[i - 1].time != 60)
         continue;
      string id = IntegerToString((long)bars[i].time);
      double offset = MathMax(5 * _Point, (bars[i].high - bars[i].low) * 0.25);
      int direction = 0;
      bool hasCandleLabel = false;
      if(InpScalpCandles && candleCount < 8)
        {
         string label = ScalpCandle(bars[i - 1], bars[i], direction);
         if(label != "")
           {
            hasCandleLabel = true;
            bool above = direction <= 0;
            color tint = direction == 0 ? clrGold : (above ? InpBearColor : InpBullColor);
            ScalpText("C_" + id, bars[i].time, above ? bars[i].high + offset : bars[i].low - offset,
                      label, label + " | candle M1 tertutup", tint, above ? ANCHOR_LOWER : ANCHOR_UPPER);
            candleCount++;
           }
        }
      if(!InpScalpSweeps || sweepCount >= 8 || i < 20 || bars[i].time - bars[i - 20].time != 20 * 60)
         continue;
      double rangeLow = bars[i - 20].low, rangeHigh = bars[i - 20].high;
      for(int j = i - 19; j < i; j++)
        {
         rangeLow = MathMin(rangeLow, bars[j].low);
         rangeHigh = MathMax(rangeHigh, bars[j].high);
        }
      bool sweepLow = bars[i].low < rangeLow && bars[i].close > rangeLow;
      bool sweepHigh = bars[i].high > rangeHigh && bars[i].close < rangeHigh;
      if(!sweepLow && !sweepHigh)
         continue;
      string sweep = sweepLow && sweepHigh ? "Sweep dua sisi" : (sweepLow ? "Sweep Low" : "Sweep High");
      // Put a simultaneous pattern and sweep on opposite sides of the bar.
      bool above = hasCandleLabel ? direction > 0 : (sweepHigh && !sweepLow);
      ScalpText("L_" + id, bars[i].time, above ? bars[i].high + 2 * offset : bars[i].low - 2 * offset,
                sweep, sweep + " | wick melewati rentang 20 candle, M1 tutup kembali",
                clrDeepSkyBlue, above ? ANCHOR_LOWER : ANCHOR_UPPER);
      sweepCount++;
     }
  }

void RefreshScalpOverlay(const bool force)
  {
   bool showZones = InpScalpZones && PeriodSeconds(_Period) <= PeriodSeconds(PERIOD_M15);
   bool showMarks = (InpScalpCandles || InpScalpSweeps) && PeriodSeconds(_Period) <= PeriodSeconds(PERIOD_M5);
   if(!showZones && !showMarks)
     { g_scalpReady = true; return; }
   datetime m1Open = iTime(_Symbol, PERIOD_M1, 0);
   if(m1Open <= 0 || (!force && m1Open == g_scalpM1Open))
      return;
   g_scalpM1Open = m1Open;
   ObjectsDeleteAll(0, SCALP_PREFIX);
   g_scalpReady = true;
   MqlRates bars[];
   if(showZones)
     {
      int count = CopyRates(_Symbol, PERIOD_M15, 1, 48, bars);
      if(count >= 9)
        {
         DrawScalpZones(bars, count, true);
         DrawScalpZones(bars, count, false);
        }
      if(count < 48)
         g_scalpReady = false;
     }
   if(showMarks)
     {
      int count = CopyRates(_Symbol, PERIOD_M1, 1, 80, bars);
      if(count >= 2)
         DrawScalpM1(bars, count);
      if(count < 80)
         g_scalpReady = false;
     }
   ChartRedraw();
  }

void DrawEvents()
  {
   int count = ArraySize(g_events);
   for(int i = 0; i < count; i++)
     {
      if(!TfEnabled(g_events[i].tf))
         continue;
      if(!WithinDistance(g_events[i].price))
         continue;
      datetime ts = IsoToServerTime(g_events[i].tsUtc);
      if(ts <= 0)
         continue;

      color c = InpBullColor;
      int   code = 233;
      if(g_events[i].dir == "BEARISH")
        {
         c = InpBearColor;
         code = 234;
        }
      else if(g_events[i].dir == "NEUTRAL")
        {
         c = clrGray;
         code = 159;
        }

      string name = S8_PREFIX + "EV_" + g_events[i].id;
      if(!CreateObj(name, OBJ_ARROW))
         continue;
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, ts);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, g_events[i].price);
      ObjectSetInteger(0, name, OBJPROP_ARROWCODE, code);
      ObjectSetInteger(0, name, OBJPROP_COLOR, c);
      ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
      StyleObj(name);

      string text = S8_PREFIX + "EVTXT_" + g_events[i].id;
      ObjectSetString(0, name, OBJPROP_TOOLTIP,
                      StringFormat("%s %s %s", g_events[i].tf, g_events[i].event, g_events[i].state));
      if(!InpCleanChart && CreateObj(text, OBJ_TEXT))
        {
         double offset = g_events[i].price * 0.0012;
         ObjectSetInteger(0, text, OBJPROP_TIME, 0, ts);
         ObjectSetDouble(0, text, OBJPROP_PRICE, 0,
                         g_events[i].dir == "BEARISH"
                         ? g_events[i].price + offset
                         : g_events[i].price - offset);
         ObjectSetString(0, text, OBJPROP_TEXT,
                         StringFormat("%s %s %s", g_events[i].tf, g_events[i].event, g_events[i].state));
         ObjectSetInteger(0, text, OBJPROP_COLOR, TfColor(g_events[i].tf));
         ObjectSetInteger(0, text, OBJPROP_FONTSIZE, MathMax(7, InpFontSize - 1));
         ObjectSetInteger(0, text, OBJPROP_ANCHOR,
                          g_events[i].dir == "BEARISH" ? ANCHOR_LEFT_LOWER : ANCHOR_LEFT_UPPER);
         StyleObj(text);
        }
     }
  }

void DrawSwings()
  {
   int count = ArraySize(g_swings);
   for(int i = 0; i < count; i++)
     {
      if(!TfEnabled(g_swings[i].tf))
         continue;
      if(!WithinDistance(g_swings[i].price))
         continue;
      datetime ts = IsoToServerTime(g_swings[i].pivotUtc);
      if(ts <= 0)
         continue;

      string name = S8_PREFIX + "SW_" + g_swings[i].tf + "_" + IntegerToString(ts) + "_" + IntegerToString(i);
      if(!CreateObj(name, OBJ_TEXT))
         continue;
      ObjectSetInteger(0, name, OBJPROP_TIME, 0, ts);
      ObjectSetDouble(0, name, OBJPROP_PRICE, 0, g_swings[i].price);
      ObjectSetString(0, name, OBJPROP_TEXT, g_swings[i].label);
      ObjectSetInteger(0, name, OBJPROP_COLOR, TfColor(g_swings[i].tf));
      ObjectSetInteger(0, name, OBJPROP_FONTSIZE, MathMax(7, InpFontSize));
      ObjectSetInteger(0, name, OBJPROP_ANCHOR,
                       (g_swings[i].label == "HH" || g_swings[i].label == "LH")
                       ? ANCHOR_LEFT_LOWER : ANCHOR_LEFT_UPPER);
      StyleObj(name);
     }
  }

void DrawTrendlines()
  {
   string timeframes[4] = {"1h", "15m", "5m", "1m"};
   for(int t = 0; t < 4; t++)
     {
      string tf = timeframes[t];
      if(!TfEnabled(tf))
         continue;
      datetime highT[2];
      double   highP[2];
      datetime lowT[2];
      double   lowP[2];
      int      highN = 0;
      int      lowN  = 0;

      int count = ArraySize(g_swings);
      for(int i = count - 1; i >= 0 && (highN < 2 || lowN < 2); i--)
        {
         if(g_swings[i].tf != tf || g_swings[i].state != "CONFIRMED")
            continue;
         bool isHigh = (g_swings[i].label == "HH" || g_swings[i].label == "LH");
         datetime ts = IsoToServerTime(g_swings[i].pivotUtc);
         if(ts <= 0)
            continue;
         if(isHigh && highN < 2)
           {
            highT[highN] = ts;
            highP[highN] = g_swings[i].price;
            highN++;
           }
         else if(!isHigh && lowN < 2)
           {
            lowT[lowN] = ts;
            lowP[lowN] = g_swings[i].price;
            lowN++;
           }
        }

      if(highN == 2)
         DrawTrendLine("S8_TR_H_" + tf, highT[1], highP[1], highT[0], highP[0], tf);
      if(lowN == 2)
         DrawTrendLine("S8_TR_L_" + tf, lowT[1], lowP[1], lowT[0], lowP[0], tf);
     }
  }

void DrawTrendLine(const string name, const datetime t1, const double p1,
                   const datetime t2, const double p2, const string tf)
  {
   if(t1 <= 0 || t2 <= 0 || t1 == t2)
      return;
   if(!WithinDistance(p1) || !WithinDistance(p2))
      return;
   if(!CreateObj(name, OBJ_TREND))
      return;
   ObjectSetInteger(0, name, OBJPROP_TIME, 0, t1);
   ObjectSetDouble(0, name, OBJPROP_PRICE, 0, p1);
   ObjectSetInteger(0, name, OBJPROP_TIME, 1, t2);
   ObjectSetDouble(0, name, OBJPROP_PRICE, 1, p2);
   ObjectSetInteger(0, name, OBJPROP_COLOR, TfColor(tf));
   ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_SOLID);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
   ObjectSetInteger(0, name, OBJPROP_RAY_LEFT, false);
   StyleObj(name);
  }

void DrawInvalidation()
  {
   string name = S8_PREFIX + "INV";
   if(!CreateObj(name, OBJ_HLINE))
      return;
   ObjectSetDouble(0, name, OBJPROP_PRICE, 0, g_invalidationPrice);
   ObjectSetInteger(0, name, OBJPROP_COLOR, InpBearColor);
   ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASHDOT);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   ObjectSetString(0, name, OBJPROP_TEXT, "INVALIDATION " + DoubleToString(g_invalidationPrice, 2));
   StyleObj(name);
  }

string UpcomingAgenda()
  {
   if(!InpShowAgenda)
      return "";
   int handle = FileOpen("stage9_agenda.txt", FILE_READ | FILE_TXT | FILE_ANSI, FILE_SHARE_READ, CP_UTF8);
   if(handle == INVALID_HANDLE)
      return "Agenda: calendar file unavailable";
   string topics[2] = {"USD", "BTC"};
   datetime closest[2] = {0, 0};
   string titles[2] = {"", ""};
   datetime now = TimeGMT();
   while(!FileIsEnding(handle))
     {
      string fields[];
      if(StringSplit(FileReadString(handle), '|', fields) != 3)
         continue;
      datetime when = (datetime)StringToInteger(fields[0]);
      if(when < now || fields[2] == "")
         continue;
      for(int i = 0; i < 2; i++)
         if(fields[1] == topics[i] && (closest[i] == 0 || when < closest[i]))
           {
            closest[i] = when;
            titles[i] = fields[2];
           }
     }
   FileClose(handle);
   string text = "";
   bool isBtc = StringFind(_Symbol, "BTC") >= 0;
   for(int i = 0; i < (isBtc ? 2 : 1); i++)
     {
      if(i > 0)
         text += "\n";
      text += topics[i] + "  ";
      if(closest[i] == 0)
         text += "No upcoming event in file";
      else
         text += TimeToString(closest[i], TIME_DATE | TIME_MINUTES) + " UTC  " + titles[i];
     }
   return text;
  }

void DrawPanelLabel(const string id, const int window,
                    const string text, const int y, const color c, const bool bold);

int PanelChunkLength(const string text, const int offset, const int maxLen)
  {
   int remaining = StringLen(text) - offset;
   int take = MathMin(maxLen, remaining);
   if(take < remaining)
     {
      int split = take;
      while(split > 0 && StringGetCharacter(text, offset + split - 1) != ' ')
         split--;
      if(split > 1)
         take = split - 1;
     }
   return MathMax(1, take);
  }

int PanelWrappedLines(const string text, const int maxLen)
  {
   int length = StringLen(text);
   if(length == 0)
      return 1;
   int lines = 0;
   int offset = 0;
   while(offset < length)
     {
      while(offset < length && StringGetCharacter(text, offset) == ' ')
         offset++;
      if(offset >= length)
         break;
      int chunk = PanelChunkLength(text, offset, maxLen);
      offset += chunk;
      lines++;
     }
   return MathMax(1, lines);
  }

int DrawPanelWrapped(const string id, const string text, int y,
                     const color c, const bool bold, const int columns,
                     const int lineH)
  {
   int length = StringLen(text);
   int offset = 0;
   int line = 0;
   while(offset < length || line == 0)
     {
      while(offset < length && StringGetCharacter(text, offset) == ' ')
         offset++;
      int chunk = offset < length ? PanelChunkLength(text, offset, columns) : 0;
      DrawPanelLabel(id + "_" + IntegerToString(offset), 0,
                     chunk > 0 ? StringSubstr(text, offset, chunk) : "", y, c, bold);
      y += lineH;
      offset += chunk;
      line++;
     }
   return y;
  }

void DrawPanel()
  {
   int rows = ArraySize(g_panelKeys);
   int lineH = MathMax(16, InpFontSize * 2);
   int chartWidth = (int)ChartGetInteger(0, CHART_WIDTH_IN_PIXELS);
   int available = chartWidth - InpPanelX - 12;
   string shortTime = StringSubstr(g_asofUtc, 0, MathMin(16, StringLen(g_asofUtc)));
   StringReplace(shortTime, "T", " ");
   string subtitle = StringFormat("%s  |  UTC %s  |  %s",
                                  g_symbol, shortTime, HumanDataStatus(g_dataStatus));
   string modeText = InpCleanChart ? "Ringkas · riset saja · order OFF" : "Semua layer aktif · riset saja";
   if(StringFind(g_symbol, "XAU") >= 0)
      modeText = "XAU/USD · ambang belum divalidasi khusus emas";
   string watchState = M5WatchState();
   string watchText = "Zona M5: " + M5WatchLabel(watchState);
   string planState = ResearchPlanState();
   string planText = (InpResearchPlanLayer == PLAN_LAYER_SCALP_SNR ? "Scalp S/R: " : "Rencana MTF: ") +
                     ResearchPlanLabel(planState);
   string reversalState = ReversalWatchState();
   string reversalText = "Reversal: " + ReversalWatchLabel(reversalState);
   bool showReversalEvidence = InpShowReversalWatch && reversalState != "STALE" &&
                               reversalState != "NO_DATA" && reversalState != "NONE" &&
                               g_reversalEvidence != "" && g_reversalEvidence != "-";
   string reversalEvidence = "Bukti: " + g_reversalEvidence;
   string meaningText = "Makna: " + PanelMeaning();
   string agendaLines[];
   int agendaRows = InpShowAgenda ? StringSplit(UpcomingAgenda(), '\n', agendaLines) : 0;
   // Consolas glyphs occupy about 3/4 of the configured point size.
   // Use the actual character width so text can use the panel before wrapping.
   int fontColumns = MathMax(6, (InpFontSize * 3 + 3) / 4);
   int longestLine = 32;
   for(int i = 0; i < rows; i++)
      longestLine = MathMax(longestLine, 22 + StringLen(HumanPanelValue(g_panelKeys[i], g_panelVals[i])));
   longestLine = MathMax(longestLine, StringLen(subtitle));
   longestLine = MathMax(longestLine, StringLen(modeText));
   if(InpShowM5Watch)
      longestLine = MathMax(longestLine, StringLen(watchText));
   if(InpResearchPlanLayer != PLAN_LAYER_OFF)
      longestLine = MathMax(longestLine, StringLen(planText));
   if(InpShowReversalWatch)
      longestLine = MathMax(longestLine, StringLen(reversalText));
   if(showReversalEvidence)
      longestLine = MathMax(longestLine, StringLen(reversalEvidence));
   longestLine = MathMax(longestLine, StringLen(meaningText));
   for(int i = 0; i < agendaRows; i++)
      longestLine = MathMax(longestLine, StringLen(agendaLines[i]));
   int desiredWidth = MathMax(320, 32 + MathMin(longestLine, 56) * fontColumns);
   int width = MathMin(400, MathMin(desiredWidth, MathMax(180, available)));
   int columns = MathMax(12, (width - 36) / fontColumns - 22);
   int messageColumns = columns + 22;
   int extra = 0;
   for(int i = 0; i < rows; i++)
      extra += PanelWrappedLines(HumanPanelValue(g_panelKeys[i], g_panelVals[i]), columns) - 1;
   g_panelLeft = InpPanelOnRight ? MathMax(0, chartWidth - width - InpPanelX) : InpPanelX;
   int headerExtra = PanelWrappedLines(subtitle, messageColumns) - 1
                   + PanelWrappedLines(modeText, messageColumns) - 1
                   + PanelWrappedLines(meaningText, messageColumns) - 1;
   if(InpShowM5Watch)
      headerExtra += PanelWrappedLines(watchText, messageColumns);
   if(InpResearchPlanLayer != PLAN_LAYER_OFF)
      headerExtra += PanelWrappedLines(planText, messageColumns);
   if(InpShowReversalWatch)
      headerExtra += PanelWrappedLines(reversalText, messageColumns);
   if(showReversalEvidence)
      headerExtra += PanelWrappedLines(reversalEvidence, messageColumns);
   int agendaColumns = MathMax(12, columns + 22);
   int agendaHeight = 0;
   for(int i = 0; i < agendaRows; i++)
      agendaHeight += PanelWrappedLines(agendaLines[i], agendaColumns);
   int height = (rows + extra + 4 + headerExtra + agendaHeight) * lineH + 16;

   int chartHeight = (int)ChartGetInteger(0, CHART_HEIGHT_IN_PIXELS, 0);
   int top = InpPanelAtBottom ? MathMax(0, chartHeight - height - InpPanelY) : InpPanelY;
   string bg = S8_PREFIX + "PANEL_BG";
   if(CreateObj(bg, OBJ_RECTANGLE_LABEL))
     {
      ObjectSetInteger(0, bg, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, bg, OBJPROP_XDISTANCE, g_panelLeft);
      ObjectSetInteger(0, bg, OBJPROP_YDISTANCE, top);
      ObjectSetInteger(0, bg, OBJPROP_XSIZE, width);
      ObjectSetInteger(0, bg, OBJPROP_YSIZE, height);
      ObjectSetInteger(0, bg, OBJPROP_BGCOLOR, InpPanelBg);
      ObjectSetInteger(0, bg, OBJPROP_COLOR, clrDimGray);
      ObjectSetInteger(0, bg, OBJPROP_BORDER_TYPE, BORDER_FLAT);
      ObjectSetInteger(0, bg, OBJPROP_BACK, false);
      ObjectSetInteger(0, bg, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, bg, OBJPROP_HIDDEN, true);
     }

   int y = top + 8;
   DrawPanelLabel("PANEL_TITLE", 0, "Analisa multi-timeframe  /  Riset saja", y,
                  clrGold, true);
   y += lineH;
   y = DrawPanelWrapped("PANEL_SUB", subtitle, y, PanelDataStatusColor(g_dataStatus), false,
                        messageColumns, lineH);
   y = DrawPanelWrapped("PANEL_MODE", modeText, y, clrLightSkyBlue, false, messageColumns, lineH);
   if(InpShowM5Watch)
      y = DrawPanelWrapped("PANEL_WATCH", watchText, y, M5WatchColor(watchState), true, messageColumns, lineH);
   if(InpResearchPlanLayer != PLAN_LAYER_OFF)
      y = DrawPanelWrapped("PANEL_PLAN", planText, y, planState == "READY" ? clrMediumSeaGreen : clrKhaki,
                           false, messageColumns, lineH);
   if(InpShowReversalWatch)
      y = DrawPanelWrapped("PANEL_REVERSAL", reversalText, y,
                           reversalState == "HTF" ? clrMediumSeaGreen : clrKhaki, false, messageColumns, lineH);
   if(showReversalEvidence)
      y = DrawPanelWrapped("PANEL_REVERSAL_EVIDENCE", reversalEvidence, y, InpPanelFg, false, messageColumns, lineH);
   y = DrawPanelWrapped("PANEL_MEANING", meaningText, y, clrKhaki, false, messageColumns, lineH);
   y += 4;
   for(int i = 0; i < agendaRows; i++)
      for(int offset = 0; offset < StringLen(agendaLines[i]); offset += agendaColumns)
        {
         DrawPanelLabel("AGENDA_" + IntegerToString(i) + "_" + IntegerToString(offset), 0,
                        StringSubstr(agendaLines[i], offset, agendaColumns), y, clrKhaki, false);
         y += lineH;
        }

   for(int i = 0; i < rows; i++)
     {
      string value = HumanPanelValue(g_panelKeys[i], g_panelVals[i]);
      string label = HumanPanelLabel(g_panelKeys[i]);
      color  c    = PanelRowColor(g_panelKeys[i], g_panelVals[i]);
      if(g_panelKeys[i] == "Warning Reasons" && value != "" && value != "NONE")
         c = clrKhaki;
      int valueLength = StringLen(value);
      int offset = 0;
      bool firstLine = true;
      while(offset < valueLength || firstLine)
        {
         while(offset < valueLength && StringGetCharacter(value, offset) == ' ')
            offset++;
         int chunk = offset < valueLength ? PanelChunkLength(value, offset, columns) : 0;
         string key = firstLine ? label : "";
         string part = chunk > 0 ? StringSubstr(value, offset, chunk) : "";
         string text = StringFormat("%-21s %s", key, part);
         DrawPanelLabel("PANEL_ROW_" + IntegerToString(i) + "_" + IntegerToString(offset),
                        0, text, y, c, false);
         y += lineH;
         offset += chunk;
         firstLine = false;
        }
     }
  }

void DrawPanelLabel(const string id, const int window,
                    const string text, const int y, const color c, const bool bold)
  {
   string name = S8_PREFIX + id;
   if(!CreateObj(name, OBJ_LABEL))
      return;
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, g_panelLeft + 8);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, name, OBJPROP_COLOR, c);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, bold ? InpFontSize + 1 : InpFontSize);
   ObjectSetString(0, name, OBJPROP_FONT, "Consolas");
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
  }
//+------------------------------------------------------------------+
