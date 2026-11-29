# Ortak kombinasyon araştırma kapsamı

Bu kuyruk **55 isim alanlı teknik kural türünü** bir araya getirir: 24 yeni
indikatör ailesi ve 31 eski Foundry/parametre yüzeyi türü. Bazı türler aynı
indikatörün farklı kural veya hesaplama sürümüdür; bunlar 55 benzersiz klasik
indikatör olarak sunulmaz. Önceki Foundry, PAPER ve dondurulmuş kohort kodları
değiştirilmez.

## Kayıtlı tasarım

- Her teknik kural türü tek başına.
- Yeni-yeni (276), yeni-eski (744), eski-eski (465) unordered aile çiftleri;
  ayrıca 55 aynı aile ikili farklı ayar tasarımı.
- Üçlüler, 4–7 kural ve 8–55 kural grupları ayrı rotasyonlarla ele alınır.
  Kayıtlı alan bütün farklı kural alt kümelerini kapsar; alt kümeler
  çalışma anında rank/unrank ile üretilir, devasa liste belleğe alınmaz.
- Günlükte 29 olay türü: 8 makro açıklama tarihi, 9 takvim koşulu ve 12
  OHLCV olayı (fiyat şoku, gap, hacim sıçraması, volatilite genişlemesi/
  daralması, kırılım, yön dönüşü, drawdown). Haftalıkta 22 olay türü
  (hafta günü koşulları kaldırılır).
- Olayların tekli, ikili, daha büyük alt kümeleri ve teknik alt kümelerle
  çapraz ürünleri ayrı kayıtlı katmanlardır. Olay birleşimi: AND, OR,
  uygun olduğunda çoğunluk; yalnızca olayda/olay dışında filtre. Teknik
  birleşim: AND, OR, üç veya daha fazla kuralda çoğunluk. Her kayıtlı
  teknik tasarım long/short/iki yön, yalnız olay tasarımları long/short
  olarak değerlendirilir. Short gerçekleşebilirlik varsayımıdır.
- Ayrı sürekli ayar kuyruğu; bağımsız periyot, kaynak, eşik, geçiş,
  yön, sıralı/filtre/ağırlıklı mantık, risk boyutu, ATR SL/TP/trailing ve
  kademeli kurallar. Makro sinyal ofseti ve geriye dönük olay penceresi
  de değişebilir. Bu bölüm sınırsız sayısal parametre uzayının eksiksiz
  taranması değil, tekrarlanabilir örneklemedir.

## Süre ve kayıt koruması

Her varlık/zaman diliminin ayrı kalıcı rank göstergesi vardır. Ortak katalog
artık aynı anda tek bir odak varlıkta ilerler. Çiftler ve temel kombinasyonlar,
çok büyük tasarım katmanlarından bağımsız ve daha sık ilerler. Sıra varlık bazında bijektif permütasyonla değişir;
performans sonucuna göre bir aile dışlanmaz. Yeni iş akışı veya ücret yok;
mevcut yürütme süresi sınırı uygulanır.

Eksik geçmiş/kaynak, tanımsız ölçüm veya yetersiz bağımsız olay sayısı
tamamlanmış deneme değildir. Engellenen rank saklanır ve değişen veriyle
yeniden incelenir; başarısız tekrar diğer yeni tasarımları aç bırakmaz.
Bekleyen ranklar nedenlerine göre 1.024 bitlik parçalar halinde kayıpsız
sıkıştırılır; önceki 64 kayıt sınırı kaldırılmıştır. Eski kayıtlar doğrulanarak
taşınır. Her veri değişiminde başlangıçta sabitlenmiş sıra sonuna kadar ayrı
yeniden kontrol turu yürür; yeni sıranın ilerlemesi eski borcu aç bırakmaz.
Bir engellenen tekrar sonrası yeni tasarım denenebilir. Her varlıkta henüz
ziyaret edilmemiş ve veri/örneklem bekleyen ranklar ayrı raporlanır.
Yürütme bütçesi korunur; çok büyük teorik alan belleğe veya veritabanına
baştan yazılmaz. Tamamlanan tasarım ve gerçek tekil backtest
sayısı ayrıdır; tekrar kimliği yeniden sayılmaz. Eski arşivler korunur.

## Yürütme ve kanıt

Kaynakta tamamlanmış OHLCV, geçmiş referanslar ve kesinleşmiş yayın tarihi
kullanılır. Makro olay ilk sonraki tamamlanmış barda görünür, işlem bir
sonraki açılıştadır; en erken kaynak kesim tarihinden sonra test yapılmaz.
En az 120 kullanılabilir bar, iki kronolojik tarihsel bölüm, her bölümde
en az üç ayrı yürütülebilir olay epizodu ve olay dışı bar gereklidir.
Olay filtresi aynı filtresiz teknik strateji ile eş maliyetli kıyaslanır.
Getiri yolu, hash, kaynak/kod kimliği ve kontrol ölçümleri kaydedilir.
Mevcut Superlab sözleşmesi aritmetik kanıtı inceleyebilir; bu ACCEPT,
bağımsız OHLCV backtest, ileri sonuç, PAPER veya LIVE onayı değildir.

Streamlit ve Actions raporunda varlık/zaman dilimi bazında ana katalog ve
temel katalog için kapsanan, kayıtlı, kalan ve veri bekleyen borç gösterilir.
Katalog sayıları çok büyüktür ve tamamlanmış işlem/backtest değildir.
Tüm matematiksel kombinasyonların kısa sürede bitmesi gerçekçi değildir.

## Hariç tutulan kaynaklar

Bağımsız saatlik Binance akış olayları, SEC/KAP, short-interest, L2,
funding/OI ve vintage gibi kaynaklar kendi saat/veri sözleşmelerine sahiptir.
Bunlar ana günlük/haftalık OHLCV kataloguna kanıtlanmamış bir join ile
dahil edilmez. Açık kalan kanallar ayrı kaynak kapsamı tablosunda gösterilir;
bunlar tamamlanmış karma test olarak sayılmaz. Bu sürüm bu kaynakların
eksik tarihsel kapsamını tamamlamaz.


## Olumsuz sonuç hafızası ve arşiv

Tamamlanmış bir çalışmanın (araştırma sürümü, varlık, strateji kimliği)
anahtarı kalıcıdır; arşivleme sonrası da aynı kimlik yeniden test edilmez.
Eksik veri/örneklem nedeniyle engellenen adaylar bundan farklıdır.
Eski olumsuz sonuçlar (gerçek keşif/doğrulama kapısı reddi, tarihsel negatif
getiri veya iflas stresi) ve işlem kanıtı olmayan kayıtlar 256'lık eşikte
daha erken arşivlenir. Diğer tamamlanmış ayrıntılar 30.000 kayıt veya
16 MiB ayrıntı eşiğinde arşivlenir; tur başına en fazla dört parti işlenir.
Büyük getiri yolları ve tam kurallar, hash ile doğrulanmış sıkıştırılmış
GitHub Release dosyalarında korunur; ancak başarılı yükleme sonrası yerel
ayrıntılar kaldırılır ve SQLite fiziksel alanı boşaltılır. Anahtar, sürüm,
varlık, tarih, veri/kod referansı, sonuç etiketi ve özet metrikler kalır.
Foundry'nin keşif ebeveynlerini seçmek için kullandığı kural ve keşif
ölçümleri de korunur. Araştırma amaçlı `pass=false` tek başına başarısızlık
değildir. Eski etiketsiz arşivler, her turda bir dosya hash ve kayıt sayısı doğrulanarak yeniden indekslenene kadar belirsiz olarak raporlanır. Legacy takvim
araştırmasında çeyrek kimliğin parçasıdır; yeni çeyrek yeni tasarımdır.
Bu süreç başka varlıkları, ayarları veya yeni araştırma sürümlerini
karalisteye almaz; PAPER ve LIVE kararları değişmez.


## Kalıcı tek varlık odak kuyruğu

Ana ortak kombinasyon işçisi, öncelikle seed listesindeki BTC-USD ile başlar
(katalogda varsa), sonra piyasalara dönüşümlü yayılır. Normal keşif, bağımsız
kaynak işleri ve PAPER takibi sürer. Aktif PAPER işlenince odak araştırmasına
her mevcut ana turda en fazla 180 saniye ayrılır. İlk 2.048 slot eski
temel bütçeyi korur; boş süre ve SQLite alanı varsa 8.192 slota kadar
devam edilir. Ek araştırma en fazla yaklaşık bir 16 MiB arşiv partisi
kadar canlı sayfa büyümesi (32 slotta bir kontrol) kullanır ve kalıcı
checkpoint sınırının üçte ikisine ulaşıldığında ek slot açmaz. 14 dakikalık
araştırma bütçesi korunur. Rapor gerçek süreyi, ek slotları, alan büyümesini
ve durma nedenini gösterir; gerçek throughput veri ve işlem maliyetine bağlıdır. Odak veri seti aynı tur içinde yeniden indirilmez.
Dört slottan sonra bir genişletme slotu verilir; tekli gösterge/olay,
ikili, karma, büyük alt küme ve ayar şeritleri ayrı kalıcı ranklarla ilerler.

Aynı varlık sonraki turlarda kalır: günlük 22.339 ve haftalık 18.601 temel
tasarımın ziyaret edilmemiş **uygulanabilir** kısmı bitmeden başka bir odak
varlığa geçilmez. Eksik geçmiş/olay kaynağı ve engellenen ranklar hiçbir
zaman tamamlanmış test sayılmaz. Temel şeritler tarandığında veya gerekli
veri yoksa varlık açık borçla askıya alınabilir; kalan borç, zaman dilimi,
durum ve dönüş tarihi saklanır. Periyodik tekrar seçimleri eski varlıklara
dönerek veri borcuna, daha büyük kombinasyonlara ve ayarlara devam eder.
Temel taramanın bitmesi tüm matematiksel kataloğun tamamlanması değildir.
Tüm mevcut ranklar ve başarısızlık kimlikleri korunur. Panelde odak,
değerlendirilen/engellenen/henüz ziyaret edilmemiş temel tasarımlar gösterilir.

Kapasite ayarlayıcısı, ilk 14 dakikalık tarama/odak evresini bağımsız PAPER ve ileri test kuyruğu süresinden ayrı ölçer. Sağlayıcı hatası nedeniyle sonuç alınamayan fakat işlenen varlık, süre kapasitesinde işlenmiş sayılır; geçerli veri kapsaması metriği ayrı kalır.

## Exact settings extension (2026-11-29)
The original family-subset ranks and original randomized settings source pool
are unchanged. The worker now also indexes a finite declared discrete
parameter grid, separately for 1d and 1w, with persistent per-asset cursors
and the existing lossless blocked-rank ledger:

- `parameter_neighbor`: one-axis changes around each metric's mid-grid
  setting, not selected using returns; practical high-priority exploration.
- `parameter_exact`: every declared single-rule parameter and comparator
  plus long, short and long/short.
- `parameter_pair_same`, `parameter_pair_cross`: unordered pairs of
  distinct registered rules within/across families, AND/OR and directions.
- `risk_exact`: the declared ATR, stop, target, trailing, partial/staged,
  maximum holding, size and confirmation grid for default single rules.
- `event_parameter_exact`, `event_parameter_pair`, `mixed_parameter_pair`:
  discrete event offsets/lookbacks/thresholds/windows, event-only/avoid,
  union/intersection, or a registered indicator as a matched control.

Counts are catalog ranks, not tests or unique economic mechanisms. Equivalent
specs reuse existing immutable identities. Missing sources/history remain
blocked, and no historical result can promote directly to PAPER. Higher-order
family subsets remain in the original lanes. A full higher-order *parameter*
Cartesian product, real-valued thresholds and unavailable market channels are
not claimed or enumerated. The pair catalogs are extraordinarily large:
runtime and storage limits continue to apply. No completion date is promised.

Cross-market lead/lag research uses strictly prior source session dates,
maximum four calendar days of staleness, discovery-only lag/direction choice,
two-observation embargo and later matched next-open reference returns against
a same-target momentum control with round-trip costs. These are diagnostic
research records, not executable fills or admission evidence.

## Joint discrete execution and intraday extension

The six new joint lanes are independent of all prior rank sequences.
They cover the declared small (one through four terms) and deep (up to
55 technical and the registered event-family count) combinations of
distinct parameterized rules and event settings, including multiple
settings of one family. Exact lanes cross these with the full registered
risk, size and confirmation grid. Ordered sequence and weighted logic
use factoradic ranks; filter tests each possible first rule. Unordered
AND/OR/majority use subsets. Near-neighbor lanes use default execution
and progress independently, to prioritize practical local variations.
Counts are mathematical catalog ranks, not economically unique strategies.
No catalogue is materialized. Lossless long chunk keys extend the prior
40-digit encoding; old keys and old cursors are unchanged.

The independent signed Binance V7 archive workflow also advances long-only
spot trials for each of 1h, 2h, 3h, 4h, 6h, 8h and 12h. Only complete
UTC groups of verified original hourly candles count. No price or trade
is fabricated across the documented halt; the most recent contiguous
segment is used, and omitted groups are reported. Macro dates are not
converted into precise intraday timestamps. Matched controls, fold return
paths, source hashes, per-lane visited/blocked/evaluated counts and a
separate persistent evidence chain are published. This is historical
research on the existing 2023–25 archive, not live intraday observation or
PAPER eligibility. Spot short execution and unavailable sub-hour/equity
intraday, point-in-time delisting/corporate action histories still require
the appropriate independently verified data. Continuous real-number
settings or every possible strategy expression are not a finite catalogue.
