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

  // Steps data
  steps = [
    {
      icon: '🔍',
      title: 'Zaman Dilimi Seç',
      desc: '15 dakika, 1 saat, 4 saat veya günlük zaman dilimlerinden stratejine uygun olanı seç.',
      tip: 'Kısa vadeli işlemler için 15m, uzun vade için 4h veya 1d tercih et.'
    },
    {
      icon: '🎯',
      title: 'Güç Filtresi Uygula',
      desc: 'Minimum Strength filtresiyle sadece güçlü sinyalleri listele. Bu puan bir başarı olasılığı değildir.',
      tip: 'Seçtiğin eşik yalnız listeyi daraltır.'
    },
    {
      icon: '📊',
      title: 'Sinyali Analiz Et',
      desc: 'Reasons düğmesinden teknik etiketleri incele. Trend, Momentum, RSI ve MACD göstergelerini değerlendir.',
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
    "detail": "Geçmiş tablosunda sinyalin bitiş zamanını gösterir. Doğrulanmamış eski kayıtlar görünümünde ise bu alan eski analiz mumunun zamanını gösterir.",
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
    symbol: '🪙', timeframeBadges: '⏱️', direction: '↗', strength: '💪', entry: '📍', current: '📡',
    change: '📊', target: '🎯', stop: '🛡️', opened: '🕒', outcome: '🏁',
    outcomePrice: '💰', ended: '🗓️', reasons: '🏷️'
  };

  toggleField(id: string): void {
    const shouldOpen = !this.indicators.find(field => field.id === id)?.active;
    for (const field of this.indicators) field.active = field.id === id && shouldOpen;
  }

  // Reason groups data
  reasonGroups = [
    {
      category: 'Trend Göstergeleri',
      color: '#00d395',
      tags: [
        { label: 'Perfect Trend', desc: 'Fiyat güçlü bir yönde ilerliyor' },
        { label: 'Uptrend', desc: 'Fiyat yukarı yönde trend içinde' },
        { label: 'Downtrend', desc: 'Fiyat aşağı yönde trend içinde' },
        { label: 'Strong Trend', desc: 'Trend ivmesi güçlü seyrediyor' },
        { label: 'Weak Trend', desc: 'Trend zayıf, yön belirsiz' },
      ]
    },
    {
      category: 'Momentum Göstergeleri',
      color: '#a78bfa',
      tags: [
        { label: 'Strong Momentum', desc: 'Hareket ivmesi yüksek' },
        { label: 'Good Momentum', desc: 'Hareket ivmesi orta-iyi' },
        { label: 'Weak Momentum', desc: 'Hareket ivmesi düşük' },
        { label: 'Bullish Momentum', desc: 'Yukarı yönlü momentum baskısı' },
        { label: 'Bearish Momentum', desc: 'Aşağı yönlü momentum baskısı' },
      ]
    },
    {
      category: 'ADX Göstergeleri',
      color: '#fb923c',
      tags: [
        { label: 'Very Strong', desc: 'ADX > 40, çok güçlü trend' },
        { label: 'Strong Signal', desc: 'ADX > 25, trend belirgin' },
        { label: 'Moderate Signal', desc: 'ADX 20-25 arası' },
        { label: 'Weak Signal', desc: 'ADX < 20, trend zayıf' },
      ]
    },
    {
      category: 'RSI Göstergeleri',
      color: '#fbbf24',
      tags: [
        { label: 'Optimal RSI', desc: 'RSI optimal alım/satım bölgesinde' },
        { label: 'Healthy RSI', desc: 'RSI dengeli seyirde' },
        { label: 'Oversold', desc: 'RSI < 30, potansiyel yükseliş fırsatı' },
        { label: 'Overbought', desc: 'RSI > 70, potansiyel düşüş riski' },
        { label: 'Neutral RSI', desc: 'RSI nötr bölgede, yön belirsiz' },
      ]
    },
    {
      category: 'MACD Göstergeleri',
      color: '#38bdf8',
      tags: [
        { label: 'Bullish MACD', desc: 'MACD pozitif momentumda' },
        { label: 'Bearish MACD', desc: 'MACD negatif momentumda' },
        { label: 'MACD Crossover Up', desc: 'Yükseliş sinyal kesişimi oluştu' },
        { label: 'MACD Crossover Down', desc: 'Düşüş sinyal kesişimi oluştu' },
      ]
    },
    {
      category: 'Hacim Göstergeleri',
      color: '#f472b6',
      tags: [
        { label: 'High Volume', desc: 'İşlem hacmi ortalamanın üzerinde' },
        { label: 'Low Volume', desc: 'İşlem hacmi ortalamanın altında' },
        { label: 'Volume Spike', desc: 'Anormal hacim artışı var' },
      ]
    },
  ];

  // FAQ data
  faqs: Array<{ open: boolean; q: string; a: string }> = [
    {
      open: false,
      q: 'Sinyaller ne sıklıkla güncelleniyor?',
      a: 'Açık sinyaller ve geçmiş listesi ekranda yaklaşık 30 saniyede bir yenilenir. Bu, her yenilemede yeni sinyal üretileceği anlamına gelmez.'
    },
    {
      open: false,
      q: 'İşlem açmak için strength değeri kaç olmalı?',
      a: 'Strength teknik koşulların puanıdır; risk veya başarı yüzdesi değildir. Filtre, seçilen eşikten düşük puanları gizler.'
    },
    {
      open: false,
      q: 'LONG ve SHORT sinyallerinin farkı nedir?',
      a: 'LONG yükseliş, SHORT düşüş yönlü teknik beklentiyi belirtir; fiyat hareketini garanti etmez. Spot işlemlerde genellikle sadece LONG sinyaller kullanılır.'
    },
    {
      open: false,
      q: 'Hangi zaman dilimi daha güvenilir?',
      a: '15m, 1h, 4h ve 1d farklı mum süreleridir. Güvenilirlik karşılaştırması için doğrulanmış performans ölçümü gerekir.'
    },
    {
      open: false,
      q: 'Reasons (Nedenler) etiketleri ne işe yarar?',
      a: 'Her etiket bir teknik analiz göstergesini temsil eder. Ne kadar çok ve farklı kategoriden etiket varsa, sinyal o kadar güçlüdür.'
    },
    {
      open: false,
      q: 'Bu sinyaller yatırım tavsiyesi midir?',
      a: 'Hayır. Platformumuz teknik analiz verileri sunar, yatırım tavsiyesi vermez. Tüm kararlar kullanıcıya aittir. Kripto para piyasaları yüksek risk içerir.'
    },
    {
      open: false,
      q: 'Entry ve Current fiyat arasındaki fark ne anlama geliyor?',
      a: 'Entry, sinyalin ilk oluştuğu andaki fiyattır ve değişmez. Current ise Binance\'dan anlık çekilen güncel fiyattır. İkisi arasındaki fark, Change sütununda yüzde olarak gösterilir.'
    },
    {
      open: false,
      q: 'Outcome sütunu nasıl çalışıyor?',
      a: 'Outcome, kayıtlı TP/SL sonucunu gösterir. Ekranın yenilenme sıklığı sonuç hesaplama sıklığı değildir; eski kayıtlardaki sonuçlar kesin işlem getirisi olarak yorumlanmamalıdır.'
    },
  ];

}
