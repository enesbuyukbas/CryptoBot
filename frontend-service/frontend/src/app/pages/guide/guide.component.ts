import { TranslatePipe } from '../../i18n/translate.pipe';
import { Component, ChangeDetectionStrategy } from '@angular/core';


@Component({
  selector: 'app-guide',
  standalone: true,
  imports: [TranslatePipe, ],
  templateUrl: './guide.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrls: ['./guide.component.css']
})
export class GuideComponent {
  flipOpen: Record<string, boolean> = {};

  readonly markets = [
  {
    "name": "Binance Spot",
    "icon": "spot",
    "kind": "Spot piyasa",
    "summary": "Kripto işlem çiftlerini spot piyasanın fiyat ve mumlarıyla analiz eder.",
    "items": [
      "15m, 1h, 4h ve 1d zaman dilimleri arasında geçiş yapabilirsiniz.",
      "Öne çıkan sinyaller, aktif sinyaller ve geçmiş kayıtlar yalnız Spot piyasasına aittir."
    ]
  },
  {
    "name": "Binance Futures",
    "icon": "futures",
    "kind": "Vadeli İşlemler",
    "summary": "Aynı analiz yaklaşımını Binance Vadeli İşlemlerinin kendi fiyat ve mumlarına uygular.",
    "items": [
      "Spot ile aynı dört zaman dilimi kullanılır; fiyatlar ve sinyal kayıtları ayrı tutulur.",
      "Aynı sembolün Spot ve Futures fiyatı, yönü veya güç puanı farklı olabilir."
    ]
  },
  {
    "name": "BIST 100",
    "icon": "equity",
    "kind": "Hisse analizi",
    "summary": "BIST 100 hisselerini tek analiz listesinde gösterir. Temel analiz aralığı kapanmış 1 saatlik mumlardır.",
    "items": [
      "Sinyaller görünümü koşulları sağlayan hisseleri, Tüm hisseler görünümü son taramadaki bütün hisseleri gösterir.",
      "Hisse satırına dokunarak EMA, RSI, MACD, ADX, hacim ve ATR değerlerini inceleyebilirsiniz.",
      "Analiz fiyatı, değerlendirme anındaki referans fiyattır. Mum kapanışı ise analize esas olan son mumun kapanış zamanını gösterir."
    ]
  }
];

  // Steps data
  steps = [
    {
      icon: '🔍',
      title: 'Piyasanı Seç',
      desc: 'Ana sayfadan Binance Spot, Binance Futures veya BIST 100 seçin. Her seçimin analiz listesi ayrıdır.',
      tip: 'Binance için zaman dilimini seçin; BIST tek hisse analizi görünümünü kullanır.'
    },
    {
      icon: '🎯',
      title: 'Listeyi Daralt',
      desc: 'Binance listesinde sembol, yön ve güç filtrelerini kullanın. BIST için hisse arayın veya Sinyaller / Tüm hisseler seçimini yapın.',
      tip: 'Seçtiğin eşik yalnız listeyi daraltır.'
    },
    {
      icon: '📊',
      title: 'Sinyali Analiz Et',
      desc: 'Binance tablosunda Göstergeler düğmesini, BIST tablosunda hisse satırını açarak analizin dayanaklarını inceleyin.',
      tip: 'Renkler gösterge kategorisini belirtir; kazanç garantisi değildir.'
    },
    {
      icon: '⚡',
      title: 'İşlem Planla',
      desc: 'Giriş fiyatı, hedef fiyat ve stop loss değerlerini not al. Risk yönetimini asla ihmal etme.',
      tip: 'Stop loss\'u her zaman kullan, tek bir işlemde çok büyük risk alma.'
    }
  ];

  // Keep the guide in the same column order as the active/history tables.
  indicators: Array<{
    id: string; name: string; value: string; short: string; detail: string;
    active: boolean;
  }> = [
  {
    "id": "symbol",
    "name": "Symbol",
    "value": "BTCUSDT",
    "short": "Analiz edilen işlem çifti",
    "detail": "BTCUSDT, Bitcoin fiyatının USDT cinsinden izlendiğini belirtir. Sembolün altındaki 1h gibi ek rozetler, aynı sembolün diğer aktif zaman dilimlerini gösterir.",
    "active": false
  },
{
  "id": "timeframeBadges",
  "name": "Zaman Dilimi Rozetleri",
  "value": "15m · 1h · 4h · 1d",
  "short": "Aynı sembolün diğer zaman dilimlerindeki sinyalleri",
  "detail": "Örneğin 15m listesindeki BTCUSDT altında 1h ve 4h görüyorsanız, bu sembolün 1 saatlik ve 4 saatlik analizlerinde de mevcut güç ve yön filtrelerinize uyan aktif sinyaller vardır. 15m = 15 dakika, 1h = 1 saat, 4h = 4 saat, 1d = günlük zaman dilimidir. Örneğin 1h listesinde 15m rozeti de görünebilir. Seçili zaman dilimi tekrar gösterilmez. Bunlar bilgi rozetleridir; aynı yönde onay veya daha yüksek başarı garantisi anlamına gelmez.",
  "active": false
},
  {
    "id": "direction",
    "name": "Direction",
    "value": "↗ LONG",
    "short": "Beklenen fiyat yönü",
    "detail": "LONG yükseliş, SHORT düşüş beklentisini ifade eder. Bunlar teknik analiz senaryolarıdır; platform sizin adınıza işlem açmaz.",
    "active": false
  },
  {
    "id": "strength",
    "name": "Strength",
    "value": "78 / 100",
    "short": "Teknik koşulların birleşik puanı",
    "detail": "Güç, analize katkıda bulunan koşulları 100 üzerinden özetler. 78 puan, %78 başarı ihtimali demek değildir. Minimum güç filtresi yalnızca listelenen sinyalleri daraltır.",
    "active": false
  },
  {
    "id": "entry",
    "name": "Entry",
    "value": "100.00",
    "short": "Kaydedilen başlangıç fiyatı",
    "detail": "Sinyalin giriş fiyatıdır ve güncel fiyat değiştikçe hareket etmez. Güncel fiyatla karşılaştırma bu değer üzerinden yapılır.",
    "active": false
  },
  {
    "id": "current",
    "name": "Current",
    "value": "102.00",
    "short": "Son alınan piyasa fiyatı",
    "detail": "Binance üzerinden alınan fiyat yaklaşık 30 saniyede bir yenilenir. Bu süre yeni sinyal üretim sıklığı değildir. Fiyat alınamazsa — görünür.",
    "active": false
  },
  {
    "id": "change",
    "name": "Change",
    "value": "+2.00%",
    "short": "Girişe göre fiyat değişimi",
    "detail": "(Güncel − Giriş) / Giriş × 100 ile hesaplanır. 100.00 giriş ve 102.00 güncel fiyat için +%2 olur. SHORT sinyalinde de fiyat artışı pozitif gösterilir; bu oran işlem kârı değildir.",
    "active": false
  },
  {
    "id": "target",
    "name": "Target",
    "value": "106.00",
    "short": "Senaryonun hedef seviyesi",
    "detail": "LONG için girişin üstünde, SHORT için altındadır. Sonuç takibinde fiyatın bu seviyeye ulaşması değerlendirilir; hedefe ulaşılması garanti değildir.",
    "active": false
  },
  {
    "id": "stop",
    "name": "Stop Loss",
    "value": "97.00",
    "short": "Senaryonun karşı yöndeki sınırı",
    "detail": "LONG için girişin altında, SHORT için üstündedir. Bu bir takip seviyesidir; platform borsada otomatik stop emri oluşturmaz.",
    "active": false
  },
  {
    "id": "opened",
    "name": "Opened At",
    "value": "02 Ara · 18:01",
    "short": "Girişin kaydedildiği zaman",
    "detail": "Kısa tarih ve saat, sinyalin kayıtlı giriş zamanını gösterir. Tam zaman bilgisini görmek için tablodaki tarihin üzerine gelebilirsiniz.",
    "active": false
  },
  {
    "id": "outcome",
    "name": "Outcome",
    "value": "Open",
    "short": "Sinyalin değerlendirme durumu",
    "detail": "Açık, henüz kesinleşmiş bir sonuç olmadığını belirtir. Hedefe Ulaştı ve Stopa Ulaştı, kronolojik takibin sonucudur. Veri boşluğu, değerlendirme için eksik fiyat geçmişi olduğunu gösterir. Geçerliliği bitip sonucu beklenen bir kayıt yeni fırsat sayılmaz; geçmişte Süresi Doldu, Yenilendi veya Belirsiz durumları da görülebilir.",
    "active": false
  },
  {
    "id": "outcomePrice",
    "name": "Outcome Price",
    "value": "106.00",
    "short": "Sonuçla birlikte kaydedilen fiyat",
    "detail": "Geçmiş tablosunda yer alır. Sonuç için kaydedilen fiyatı gösterir; güncel piyasa fiyatı değildir. Kayıtta fiyat bulunmuyorsa — görünür.",
    "active": false
  },
  {
    "id": "ended",
    "name": "Ended At",
    "value": "02 Ara · 19:12",
    "short": "Sonucun kaydedildiği zaman",
    "detail": "Geçmiş tablosunda sinyalin bitiş zamanını gösterir.",
    "active": false
  },
  {
    "id": "reasons",
    "name": "Reasons",
    "value": "Perfect Trend +4",
    "short": "Analizi destekleyen koşullar",
    "detail": "Göstergeler düğmesine basınca teknik etiketler açılır. +4, ilk etiket dışında dört etiket daha olduğunu belirtir. Renkler kategorileri ayırır; etiket sayısı tek başına güvenilirlik ölçüsü değildir.",
    "active": false
  }
];

  readonly fieldIcons: Record<string, string> = {
    symbol: 'M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0M9 9h6M9 12h6M9 15h6',
    timeframeBadges: 'M9 2h6M12 2v3M18 5l2 2M20 13a8 8 0 1 1-16 0 8 8 0 0 1 16 0M12 9v4l3 2',
    direction: 'M4 17l6-6 4 3 6-9M14 5h6v6',
    strength: 'M5 20v-5M10 20V11M15 20V7M20 20V3',
    entry: 'M14 4h6v16h-6M3 12h12M10 7l5 5-5 5',
    current: 'M2 12h4l3-7 5 14 3-7h5',
    change: 'M5 19L19 5M8 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0M20 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
    target: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 11v2',
    stop: 'M12 3l8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3M8 12h8',
    opened: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
    outcome: 'M5 21V3M5 4h7l1 2h6v10h-7l-1-2H5',
    outcomePrice: 'M3 5h18v14H3V5M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0M5 12h1M18 12h1',
    ended: 'M5 5h14v16H5V5M8 3v4M16 3v4M5 10h14M8 15l2 2 5-4',
    reasons: 'M3 3h8l10 10-8 8L3 11V3M7 7h.01'
  };

  toggleField(id: string): void {
    const shouldOpen = !this.indicators.find(field => field.id === id)?.active;
    for (const field of this.indicators) field.active = field.id === id && shouldOpen;
  }

  // Labels and conditions match the current signals.py producer.
  openReasonCode: string | null = null;
  toggleReason(code: string): void {
    this.openReasonCode = this.openReasonCode === code ? null : code;
  }
  reasonGroups = [
  {
    "category": "Trend Göstergeleri",
    "color": "#00d395",
    "summary": "Fiyat ve hareketli ortalamaların dizilimi",
    "tags": [
      {
        "code": "TREND_PERFECT",
        "label": "Perfect Trend",
        "desc": "Fiyat ve EMA çizgileri yönle uyumlu",
        "detail": "LONG için fiyat > EMA20 > EMA50 > EMA200; SHORT için sıralama tersidir. “Kusursuz” etiketi bu dizilimin adıdır, hatasız tahmin anlamına gelmez."
      }
    ]
  },
  {
    "category": "Momentum Göstergeleri",
    "color": "#a78bfa",
    "summary": "Fiyat hareketinin yönü ve büyüklüğü",
    "tags": [
      {
        "code": "MOMENTUM_STRONG",
        "label": "Strong Momentum",
        "desc": "Yönle uyumlu ROC büyüklüğü %5 üzerinde",
        "detail": "ROC, fiyatın 10 mum önceye göre yüzde değişimidir. LONG için ROC > %5; SHORT için ROC < −%5 olduğunda bu etiket kullanılır."
      },
      {
        "code": "MOMENTUM_GOOD",
        "label": "Good Momentum",
        "desc": "ROC büyüklüğü %3 üzerinde, %5 veya altında",
        "detail": "LONG için %3 < ROC ≤ %5; SHORT için −%5 ≤ ROC < −%3 aralığıdır. Aynı analizde daha güçlü momentum etiketiyle birlikte verilmez."
      },
      {
        "code": "MOMENTUM_POSITIVE",
        "label": "Momentum Positive",
        "desc": "Pozitif ROC: %2 üzerinde, %3 veya altında",
        "detail": "LONG yönünde %2 < ROC ≤ %3 koşulunu gösterir. Sinyal üretimi ayrıca seçili zaman diliminin momentum eşiğine ve diğer filtrelere bağlıdır."
      },
      {
        "code": "MOMENTUM_NEGATIVE",
        "label": "Momentum Negative",
        "desc": "Negatif ROC: −%3 ile −%2 arası",
        "detail": "SHORT yönünde −%3 ≤ ROC < −%2 koşulunu gösterir. Sinyal üretimi ayrıca seçili zaman diliminin momentum eşiğine ve diğer filtrelere bağlıdır."
      }
    ]
  },
  {
    "category": "ADX Göstergeleri",
    "color": "#fb923c",
    "summary": "Trendin gücü; yükseliş veya düşüş yönü değil",
    "tags": [
      {
        "code": "ADX_VERY_STRONG",
        "label": "Very Strong",
        "desc": "ADX > 50",
        "detail": "Bot, ADX 50 değerinin üzerindeyken en yüksek ADX katkısını verir. Bu etiket tek başına yön belirtmez."
      },
      {
        "code": "ADX_STRONG",
        "label": "Strong Signal",
        "desc": "40 < ADX ≤ 50",
        "detail": "ADX 40 üzerinde ve 50 veya altındadır. Bu, ADX kategorisinin değerlendirmesidir; sinyalin toplam güç puanı değildir."
      },
      {
        "code": "ADX_MODERATE",
        "label": "Moderate Signal",
        "desc": "30 < ADX ≤ 40",
        "detail": "ADX 30 üzerinde ve 40 veya altındadır. Rehberdeki aralıklar, mevcut botun etiketleme eşiklerini gösterir."
      }
    ]
  },
  {
    "category": "RSI Göstergeleri",
    "color": "#fbbf24",
    "summary": "Momentumun RSI içindeki konumu",
    "tags": [
      {
        "code": "RSI_OPTIMAL",
        "label": "Optimal RSI",
        "desc": "40 ≤ RSI ≤ 60",
        "detail": "RSI 40–60 aralığındadır; iki sınır da dahildir. Bu bölge botun puanlama tercihidir, tek başına alım veya satım kararı değildir."
      },
      {
        "code": "RSI_HEALTHY",
        "label": "Healthy RSI",
        "desc": "30 < RSI < 40 veya 60 < RSI < 70",
        "detail": "RSI 30 ile 70 arasındadır ancak 40–60 aralığına girmez. Önce Uygun RSI koşulu kontrol edildiği için iki etiket birlikte verilmez."
      }
    ]
  },
  {
    "category": "MACD Göstergeleri",
    "color": "#38bdf8",
    "summary": "MACD ile sinyal çizgisinin ilişkisi",
    "tags": [
      {
        "code": "MACD_BULLISH",
        "label": "Bullish MACD",
        "desc": "MACD, sinyal çizgisinin üzerinde",
        "detail": "LONG analizinde MACD sinyal çizgisinin üzerindedir ve son mumda yeni yukarı kesişim oluşmamıştır. MACD değerinin sıfırdan büyük olması şart değildir."
      },
      {
        "code": "MACD_BEARISH",
        "label": "Bearish MACD",
        "desc": "MACD, sinyal çizgisinin altında",
        "detail": "SHORT analizinde MACD sinyal çizgisinin altındadır ve son mumda yeni aşağı kesişim oluşmamıştır. MACD değerinin sıfırdan küçük olması şart değildir."
      },
      {
        "code": "MACD_CROSS_UP",
        "label": "MACD Crossover Up",
        "desc": "MACD son mumda sinyal çizgisini yukarı geçti",
        "detail": "Önceki mumda MACD sinyal çizgisinde veya altındayken, son mumda üzerine çıkmıştır. LONG analizine katkı sağlar."
      },
      {
        "code": "MACD_CROSS_DOWN",
        "label": "MACD Crossover Down",
        "desc": "MACD son mumda sinyal çizgisini aşağı geçti",
        "detail": "Önceki mumda MACD sinyal çizgisinde veya üzerindeyken, son mumda altına inmiştir. SHORT analizine katkı sağlar."
      }
    ]
  },
  {
    "category": "Hacim Göstergeleri",
    "color": "#f472b6",
    "summary": "Son mum hacminin 20 mum ortalamasına oranı",
    "tags": [
      {
        "code": "VOLUME_HIGH",
        "label": "High Volume",
        "desc": "Hacim / ortalama > 1,5",
        "detail": "Son mumun hacmi, son 20 mumun ortalama hacminin 1,5 katından fazladır. Ortalamaya son mum da dahildir. Hacim tek başına fiyat yönünü söylemez."
      },
      {
        "code": "VOLUME_ABOVE_AVG",
        "label": "Volume Above Avg",
        "desc": "1,2 < hacim / ortalama ≤ 1,5",
        "detail": "Hacim, son 20 mum ortalamasının 1,2 katından fazla ve 1,5 katı veya altındadır. Daha yüksek oranlarda Yüksek Hacim etiketi kullanılır."
      }
    ]
  }
];

  toggleFaq(index: number): void {
    const shouldOpen = !this.faqs[index].open;
    this.faqs.forEach((faq, i) => faq.open = i === index && shouldOpen);
  }

  faqs: Array<{ open: boolean; q: string; a: string }> = [
  {
    "open": false,
    "q": "Sinyaller ne sıklıkla güncelleniyor?",
    "a": "Binance listeleri yaklaşık 30 saniyede, BIST analiz görünümü 1 dakikada, BIST piyasa kartları 5 dakikada bir yenilenir. Ekranın yenilenmesi yeni analiz üretmez. BIST taraması hafta içi planlı saatlerde çalışır; Binance analizleri seçilen zaman dilimine bağlıdır."
  },
  {
    "open": false,
    "q": "Neden bazı sembollerde sinyal yok?",
    "a": "Bot her sembol için sinyal üretmez. Yeterli geçmiş veri bulunmalı ve trend, momentum ile diğer analiz koşulları sağlanmalıdır. Filtreleriniz de listede hangi sinyallerin göründüğünü belirler."
  },
  {
    "open": false,
    "q": "Güç puanı ve gösterge sayısı ne anlatır?",
    "a": "Güç, teknik koşulların 100 üzerinden birleşik puanıdır; başarı yüzdesi değildir. Göstergeler puana farklı katkılar yapar. Bu yüzden daha çok etiket, tek başına daha güçlü bir sinyal anlamına gelmez."
  },
  {
    "open": false,
    "q": "Hangi zaman dilimini seçmeliyim?",
    "a": "15m, 1h, 4h ve 1d analizde kullanılan mumun süresini belirtir. Kısa zaman dilimleri daha kısa vadeli hareketleri gösterir. Zaman dilimi tek başına güvenilirlik veya başarı ölçüsü değildir; aynı sembolde farklı yönler görülebilir."
  },
  {
    "open": false,
    "q": "Giriş, güncel fiyat ve değişim nasıl okunur?",
    "a": "Giriş, sinyalin kayıtlı başlangıç fiyatıdır; güncel fiyat yenilendikçe değişmez. Değişim, güncel fiyatın girişe göre yüzde farkıdır. SHORT sinyalinde fiyatın düşmesi senaryonun yönüne uygundur; bu sütun gerçekleşmiş işlem getirisi göstermez."
  },
  {
    "open": false,
    "q": "Aktif sinyal ile geçmiş kayıt arasındaki fark nedir?",
    "a": "Aktif listede geçerliliği devam eden açık sinyaller yer alır. Hedefe veya Stop Loss seviyesine ulaşan ya da geçerlilik süresi biten sinyaller geçmişte gösterilir. Sürenin dolması, hedefe veya Stop Loss seviyesine ulaşıldığı anlamına gelmez."
  },
  {
    "open": false,
    "q": "Sonuç neden henüz belli değil?",
    "a": "Hedef ve Stop Loss temasları zaman sırasına göre değerlendirilir. Gerekli piyasa verisi eksikse sonuç kesinleştirilmez; veri tamamlandığında değerlendirme sürer. Güncel fiyatın bir seviyeyi geçmiş görünmesi, o seviyeye ilk ulaşıldığını tek başına kanıtlamaz."
  },
  {
    "open": false,
    "q": "Platform benim adıma işlem açıyor mu?",
    "a": "Hayır. TrendiePilot teknik analiz senaryolarını gösterir; sizin adınıza alım veya satım yapmaz. LONG yükseliş, SHORT düşüş yönlü senaryoyu belirtir. Sinyaller yatırım tavsiyesi veya sonuç garantisi değildir."
  }
];

}
