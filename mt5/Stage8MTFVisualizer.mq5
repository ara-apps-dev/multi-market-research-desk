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
#property version     "1.00"
#property description "Stage 8 MTF visualizer: AOI/struktur/state dari file bridge. Tanpa order."
#property indicator_chart_window
#property indicator_plots 0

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
      if(LoadBridge())
        {
         RedrawAll();
         return;
        }
     }
   if(agendaChanged && InpShowPanel)
      RedrawAll();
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
