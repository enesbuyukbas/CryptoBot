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

  // Indicators data
  indicators: Array<{
    icon: string; name: string; active: boolean;
    short: string; detail: string; example: string;
  }> = [
    {
      icon: '💪', name: 'Strength (Güç)', active: false,
      short: 'Teknik koşulların birleşik puanı (0–100)',
      detail: 'Birden fazla teknik göstergenin birleşik skoru. Ne kadar yüksekse sinyal o kadar güçlüdür.',
      example: '85 puan → Güçlü sinyal, 60 puan → Orta seviye'
    },
    {
      icon: '⏱️', name: 'Timeframe (Zaman)', active: false,
      short: 'Sinyalin üretildiği mum zaman dilimi',
      detail: '15m = 15 dakikalık mumlar. Zaman dilimi analizdeki mum süresini belirtir; tek başına güvenilirlik ölçüsü değildir.',
      example: '4h sinyal = Birkaç günlük trend'
    },
    {
      icon: '🎯', name: 'Target (Hedef)', active: false,
      short: 'Hesaplanan hedef fiyat seviyesi',
      detail: 'ATR (Average True Range) bazlı hesaplanır. LONG\'da giriş fiyatının üstünde, SHORT\'da altındadır.',
      example: 'Giriş $1.00 → Hedef $1.10 (+%10)'
    },
    {
      icon: '🛡️', name: 'Stop Loss', active: false,
      short: 'Zararı sınırlamak için çıkış noktası',
      detail: 'Bu seviyeye ulaşılırsa işlemden çıkılmalıdır. Risk yönetiminin temelidir.',
      example: 'Giriş $1.00 → Stop $0.95 (-%5 zarar limiti)'
    },
    {
      icon: '📅', name: 'Opened At', active: false,
      short: 'Sinyalin üretildiği tarih ve saat',
      detail: 'Sinyalin ne zaman oluştuğunu gösterir. Eski sinyaller için piyasa koşulları değişmiş olabilir.',
      example: '4h ago → 4 saat önce oluştu'
    },
    {
      icon: '💰', name: 'Entry (Giriş Fiyatı)', active: false,
      short: 'Sinyalin ilk açıldığı andaki fiyat',
      detail: 'Sinyal ilk oluştuğunda coin hangi fiyattaydı. Güncellenmez, sabittir. Hedef ve stop loss bu fiyata göre hesaplanmıştır.',
      example: 'Entry: $0.0447 → Bu fiyattan işlem planlanmış'
    },
    {
      icon: '📡', name: 'Current (Güncel Fiyat)', active: false,
      short: 'Coinin anlık piyasa fiyatı',
      detail: 'Binance\'dan canlı olarak çekilen güncel fiyat. Yaklaşık 30 saniyede bir yenilenir; veri alınamazsa — gösterilir.',
      example: 'Current: $0.0512 → Şu an piyasadaki fiyat'
    },
    {
      icon: '📊', name: 'Change (Değişim)', active: false,
      short: 'Giriş fiyatından bu yana yüzde değişim',
      detail: 'Entry fiyatına göre mevcut fiyatın ne kadar değiştiğini gösterir. Yüzde, fiyat farkıdır; işlem ücreti ve gerçekleşmiş getiri hesabı değildir.',
      example: '+5.2% → Giriş fiyatından %5.2 yükselde'
    },
    {
      icon: '🏆', name: 'Outcome (Sonuç)', active: false,
      short: 'Sinyalin TP veya SL\'e ulaşıp ulaşmadığı',
      detail: 'Sistem her çalıştığında açık sinyallerin fiyatını kontrol eder. Hedef fiyata ulaşıldıysa TP Hit, stop loss seviyesi geçildiyse SL Hit gösterilir.',
      example: 'TP Hit → Hedef fiyata ulaşıldı | SL Hit → Stop loss tetiklendi | Open → Henüz sonuçlanmadı'
    },
    {
      icon: '🏷️', name: 'Reasons (Nedenler)', active: false,
      short: 'Sinyali tetikleyen göstergeler',
      detail: 'Her etiket bir teknik analiz göstergesini temsil eder. Ne kadar çok ve çeşitli etiket varsa sinyal o kadar sağlamdır.',
      example: 'Perfect Trend + Strong Momentum + Optimal RSI = Çok güçlü sinyal'
    },
  ];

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
