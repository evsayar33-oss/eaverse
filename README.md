# Eaverse

Eaverse kripto, ABD ve BIST teknik adaylarını güncel fiyatlarla PAPER portföyde sınar. Hisse adayları ilk uygun sonraki borsa seansında başlar. Hisse getirileri sağlayıcının düzeltilmiş fiyatlarına dayanır. Geçmiş fiyat revizyonları ileri testi durdurur.

Araştırma işi tanımlı kamuya açık depoların README sürümlerini kontrol eder. Desteklenen gösterge adlarından tekli ve ikili deneyler üretir. Kaynak belge kimliğini saklar ve varlık başına deney bütçesinin dörtte birini bu kuyruğa ayırır.

## Varlık evreni ve sürekli tarama

| Piyasa | Varlık listesi | Günlük veri | En fazla varlık/tur |
|---|---|---|---:|
| ABD | SEC borsa kotu listesi, Nasdaq Trader yedeği ve başlangıç ETF'leri | Yahoo | 40 |
| BIST | KAP pay piyasası ve BYF pazarları, BIST BYF listesi | Yahoo | 32 |
| Kripto / yerel spot token | Coinbase, Binance, Bybit, OKX, Bitget, Gate, Kraken | Her parite kendi borsasının tamamlanmış UTC günlük mumları | 24 (adaptif kapasite ile) |

Saatte bir tur planlanır; aynı anda yalnızca bir kalıcı araştırma turu çalışır. Liste kaynakları günlük yenilenir. Canlı ABD listesi erişilemezse son başarılı liste veya tarihli SEC kopyası kullanılır. Rapor canlı liste, önbellek ve bu kopyayı ayırt eder. Kuyruk her turda aktif PAPER varlıklarına öncelik verir. Kalan kapasite yeni sembollere ve daha önce işlem verisi doğrulanan varlıklara ayrılır. Her aday en az 600 ardışık tamamlanmış günlük bar ister. Yeni kotlar ve fiyat verisi eksik semboller raporda ayrı görünür. Listenin tamamı birden çok turda taranır. Mevcut BIST ve ABD listeleri geçmiş endeks üyeliğini, delist verisini ve geçmişteki tüm şirketleri kapsamaz.

Yeni Bitget, Gate ve Kraken listeleri ve OHLCV uçları ücretsiz, anahtarsız ve araştırma amaçlıdır. Borsa, parite ve kotasyon para birimi ayrı veri kimliğidir; Gate gibi sınıfı belirsiz spot tokenlardan dayanak varlık eşdeğerliği çıkarılmaz. Kraken OHLC ucu en fazla 720 tamamlanmış gün verir; daha eski günler varmış gibi gösterilmez. Eksik/bitmemiş mumlar, zaman dizisi boşlukları ve çelişkili OHLCV değerleri kabul edilmez. Geçici HTTP/bağlantı hatalarında aynı adres sınırlı tekrar denenir; farklı borsa veya sentetik veri ile doldurma yapılmaz. Yeni borsa kaynakları PAPER yetkisi almaz; mevcut dondurulmuş kaynaklar ve kanıtlar değişmez.

## Teknik deneyler

- Temel katalogda 34.636 yapı vardır. Araştırma SMA, EMA, momentum, kırılım, RSI, hacim, oynaklık, ATR ve Bollinger'a ek olarak MACD, stokastik, ADX, OBV, hacim ağırlıklı ortalama ve ortalamaya dönüş kurallarını dener.
- Keşif aynı göstergeyi farklı pencere ve eşiklerle, tek başına veya birden çok koşulla sınar. Oy eşiği, sinyal teyidi ve pozisyon boyutu da değişebilir. Uygun keşif sonuçları, aynı varlık veya başka piyasalarda benzer kuralları denemek için başlangıç olarak kullanılır.
- Varlık başına bir turda en fazla 24 yeni teknik deneme yapılır. Deneme kimlikleri tekrarları önlemek için saklanır. Aday seçimi keşif dönemine dayanır. Üç kronolojik bölümde çift maliyet ve gecikme uygulanır. Aday daha yakın 180 günlük pencerede yeniden taranır. Tarihsel dönemler tekrar kullanılabilir ve bu tarama ileri tarihli kanıtın öncesindeki elemedir.
- Kripto adayında kural, maliyet, veri parmak izi ve ilk sanal işlem tarihi sabitlenir. Normal PAPER ayrı ve dondurulmuş bir protokoldür; genişletilmiş koşullu PAPER için aday, varlık veya piyasa kotası yoktur. Piyasanın günlük kapanışı yayımlandıktan sonra bir bar beklenir. PAPER doğrulaması 90 getiri barı, en az sekiz tamamlanmış işlem, çift maliyet sonrası nakit ve al-tut kıyaslarının aşılması, kasanın sıfırlanmaması, en fazla 180 takvim günlük zirveye dönüş süresi ve çoklu testleri hesaba katan ön kayıtlı yaklaşık HAC eşiği ister.

Yeni [24 aileli genişletilmiş indikatör araştırması](docs/INDICATOR_RESEARCH_V1.md) günlük ve haftalık tekli/çoklu deneyleri kendi kalıcı kuyruğunda yürütür. Tamamlanan testler panelde ayrı sayaçlarla yayımlanır; mevcut PAPER denemeleri değişmez.

[Ortak kombinasyon kapsamı](docs/COMBINATION_COVERAGE_V1.md) yeni ve eski teknik aileleri, takvim, makro ve OHLCV olaylarını varlık bazlı kalıcı kuyrukta çapraz sınar. Kayıtlı, tamamlanan ve bekleyen kapsam ayrı raporlanır.

## Haber ve takvim deneyleri

ABD TÜFE, ÜFE, istihdam, GSYH, kişisel gelir ve harcamalar (PCE), JOLTS ve perakende satış açıklamaları ile FOMC kararları taranır. BLS ve Fed arşivleri ile St. Louis Fed'in ALFRED yayımlanma tarihleri kullanılır. Kaynak kesintisi uzarsa olay testi bilinen arşiv tarihinde biter. Her piyasanın ilk uygun işlem açılışından başlayarak takip eden birinci, ikinci ve üçüncü işlem günleri ayrı sınanır. Veri, duyuru günü açılışının sonradan bilinen haberle etkilenmesini önlemek için bu açılışı testin dışında bırakır.

Aşağıdaki hipotezler her varlık için dönüşümlü sınanır:

- Tek olay, iki olayın kesişimi veya birleşimi ve bir önceki olayın yakın geçmişte olması.
- Haftanın günü, ayın ilk ve son üç takvim günü ile haber ve haftanın günü kesişimleri.
- İşlemi olay penceresiyle sınırlama veya olay penceresinde pozisyonu kapatma.
- Al-tut, sabit teknik kurallar ve keşif adayları üzerinde filtreli versiyonu aynı filtresiz stratejiyle kıyaslama.

Her test net getiri, düşüş, işlem sayısı ve olay gözlemi sayısı kaydeder. Actions çıktısındaki `event-daily.jsonl`, son tarihsel pencerenin gün gün masraf sonrası strateji ve kıyas getirisini taşır. Aynı olay tasarımı yeni çeyrek verisiyle yeniden sınanabilir. Testler duyuru tarihini kullanır. Beklentiye göre sürpriz büyüklüğü, gün içi fiyat tepkisi ve şirket haberleri bu sürümde kapsama dahil değildir. Olay sonuçları tarihsel araştırmadır. Otomatik PAPER kabul kapısı teknik adaylar içindir.

## Çalıştırma ve koruma

- [Autonomous research](../../actions/workflows/research.yml) yerleşik kayıt noktasını açar. Güncellemeler bu kaydı devralır. `bootstrap` seçeneği yalnızca boş depo kurulumu içindir. Eksik veya bozuk yerleşik kayıt, araştırmayı durdurur.
- [Research watchdog](../../actions/workflows/watchdog.yml) tekrarlayan hata ve çalışma boşluklarını izler. Telegram için Actions secrets içinde `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` tanımlanır. Gönderim yapılamadığında önemli olaylar GitHub Issue kaydına düşer.
- [Research state](../../releases/tag/research-state-v1) son üç sıkıştırılmış SQLite kayıt noktasını taşır. 30.000 ayrıntılı kayıt toplandıkça özetler, kurallar ve doğrulama ayrıntıları tarihli Release arşivine yazılır. Yükleme özeti doğrulanınca aktif kayıt, deneme kimliğini, öğrenme için gerekli sonucu ve arşiv bağlantısını saklar. PAPER kayıtları aktif dosyada kalır. Günlük rapor çıktıları yedi gün tutulur.
- `reference/quant_superlab` kaynak depoyu sabit bir sürümde gösterir. `git submodule update --init` ile açılabilir. Tarihsel araştırma veya PAPER sonucu tek başına gelecekteki getiri hakkında garanti vermez.

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m eaverse.engine --market CRYPTO --assets-per-market 5 --budget 6 --event-budget 4
```

## Streamlit PAPER paneli

Streamlit Community Cloud'da depo olarak `evsayar33-oss/eaverse`, dal olarak `main` ve giriş dosyası olarak `app.py` seçilir. Python 3.12 ile yerelde `streamlit run app.py` çalışır.

Panel, araştırma işi kalıcı kaydı doğruladıktan sonra yayımlanan küçük bir JSON dosyasını okur. Panel için Streamlit secret'ı veya kişisel GitHub token'ı gerekmez. Açık panel, yayımlanan kaydı beş dakikada bir kontrol eder. Ölçümler araştırma turlarında ilerler. Telegram için GitHub Actions'ta yalnızca `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` gerekir. `github.token` GitHub tarafından iş çalışırken verilir.

Aktif ve tamamlanan adaylar ayrı görüntülenebilir. PAPER sekmesi son tamamlanmış getiri barına kadar maliyet sonrası kümülatif getiri, al-tut ve nakit kıyası, düşüş ve işlem istatistiklerini gösterir. Yeterli seri oluştuğunda Sharpe, Sortino ve oynaklık görünür. İşlem kazanma oranı, beklenti ve kâr faktöründe tam kapanan pozisyon dönemleri sayılır. Geçmiş test sekmesi adayın izlemeye alınmadan önceki keşif ve yakın dönem testlerinin dondurulmuş değerlerini gösterir. Eski kayıtların saklamadığı alanlarda veya hesaplama için gözlem yetersizse değer boş kalır.


Yeni risk ve koşullu PAPER sözleşmesi: [Capital survival and recovery v2](docs/CONDITIONAL_PAPER_V2.md). Tarihsel %25 kararları yalnızca eski sözleşmenin denetim kaydıdır.

### Role-aware EMA/indicator synthesis

The independent `coverage-role-confluence-v1` engine tests EMA 9/21/50/100
alignment, cross, pullback and breakout with separate confirmations, holding and
exit rules. It visits all assets in the normal research rotation, adds explicit
long/short/neutral semantics, non-EMA trend/trigger roles and completed higher-timeframe confirmation inspired
by Tier-1. Full registered family subsets, alternative period stacks and
parameter variations advance by durable rank. Historical candidates enter the
existing Superlab/conditional-PAPER process without changing prior experiments.
See [role-aware research design](docs/ROLE_CONFLUENCE.md).

### Adaptive economic-mechanism research and young listings

Every rotated BIST, US and crypto asset with sufficient validated history advances a separate daily/weekly economic-mechanism catalog, regardless of the EMA focus asset. Twelve calculations cover liquidity sweeps, compression/breakouts, volume absorption, robust median/MAD reversals, risk-adjusted momentum, path efficiency, volume-weighted cost reclamation, signed volume flow, upside/downside semivariance asymmetry, gap reversals, breakout retests and range expansion. OHLCV proxies do not establish actual order-book liquidity or buyer identity. The deterministic lanes cover single settings, all 66 mechanism pairs, 660 mechanism/indicator family pairs and 4,017 higher mechanism subsets, with recurring parameter, direction, vote/sequence, context, volume and exit variants. Counts describe the catalog, not completed tests. Exact identities and persistent cursors prevent repeated execution of unchanged hypotheses.

Discovery-only feedback creates frozen child hypotheses from negative returns, no entries, excessive underwater duration or positive discovery evidence. The discovery/validation split is retrospective and not an untouched holdout: repeated research can overfit it. Validation outcomes do not select mutations. Each evaluated child saves a path checksum and goes through the existing pinned qualification and conditional PAPER recheck; neither a positive screen nor a smaller risk size guarantees capital survival.

Young listings (including genuinely short histories after a provider integrity boundary) are no longer rejected solely for having fewer than 600 completed daily bars. The existing source, exact latest completed session, contiguous OHLCV and frozen data checks remain required. Thirty validated bars allow preregistration of twelve compact mechanism hypotheses as signals become defined. From 60 bars, two new compact pair hypotheses per fresh data boundary are preregistered until the 66 pair catalog is covered or the listing enters full history research. Only subsequent completed trading days count; the initial history is warmup, not performance. Observation is 90 bars, automatically extended in 90-bar increments up to 270 bars solely for inadequate entry evidence. Prefix revision after observation holds the original experiment; zero-observation revision creates an audited future-only registration. A positive forward experiment remains research-only; it cannot enter normal or conditional PAPER by bypassing the historical proof gate. No live orders and no new external provider or synthetic prices are introduced. Binance listing requests omit the permission matrix and request active spot instruments to address observed oversized source responses without raising the byte limit or changing venue identity.

### Pozitif ama örneklemi az stratejiler: bağımsız ileri kanıt

Keşif ve tarihsel doğrulama net getirileri ayrı ayrı pozitif olduğu halde işlem sayısı veya geçerli geçmiş/olay örneklemi yetersiz kalan yerel motor stratejileri ayrı ileri araştırma kuyruğuna aktarılır. Eski kayıtların tam özgün kanıtı gerekli olduğunda doğrulanmış arşivden alınır. Gerçek tarihsel kayıp, sermaye sıfırlanması, toparlanma süresi ihlali ve geçersiz kanıt bu yolu kullanamaz. Kayıt tarihinden sonraki 90 strateji barı ölçülür (haftalık stratejide tamamlanmış haftalar); az işlemde önceden belirlenmiş 180 ve 270 bar sınırlarına uzatılır. Olumlu ve yeterli ileri kanıt, güncel tarihsel risk kontrolü ve değişmemiş veri/olay kaynağı ile yeni, koşullu PAPER kaydı oluşturabilir. İlk ileri testin sonucu mühürlenir ve ayrı görünür. Normal PAPER veya LIVE onayı değildir. Mevcut koşullu adaylar ve gözlem başlangıçları korunur.

Streamlit'in üst menüsünde **Koşullu PAPER** tüm yayımlanmış aktif koşullu kayıtları (varlık, kimlik, model, periyot, yön, geçmiş ve ileri getiri, ilerleme, işlem sayısı, kaynak ve sabit kurallar) filtrelenebilir şekilde gösterir. **İleri testler** görünümü pozitif ancak kanıtı yetersiz stratejiler ile kısa geçmiş gözlemlerini birbirinden ayırır. Henüz kayıt yapılmamış adayları gözlem başlamış gibi saymaz. Aktif listelere 50 satır sınırı uygulanmaz.

## Araştırma Kapsamı ve Kontrol Alanı

- Günlük/haftalık indicator sırası ve veri borcu: `indicator_pending`, `coverage_cursor`; raporda `indicators.*.pending_count`, `available_bars`, `required_bars`. Yeni sıralar ile bekleyenler dönüşümlü işlenir; tanımsız değer ve kısa tarih silinmez.
- `positive_forward_restarts`: 270 bar sonunda işlem kanıtı yetersiz geçen pozitif adayların eski mühürlü sonucu korunur ve yeni bağımsız dönem kuyruğa alınır.
- `short_history`, `combination_coverage`, `combination_external_sources` alanları ayrı kapsamı gösterir; tanımlı kataloğun tamamı ölçüldü denmez. Diğer zaman dilimleri ve kaynağı olmayan kombinasyonlar için ayrı modüllerin durumunu kontrol et.
- Kaynak, tarih, maliyet, PAPER/LIVE ve sermaye güvenliği kapıları değişmez.

### Bağımsız bütün katalog ileri gözlemi

- `independent_catalog_forward`: günlük ve haftalık indicator ve kombinasyon kataloglarının bağımsız, kalıcı rank sırası. Tarihsel getiri, işlem sayısı veya kazanan olma koşulu yoktur. Her kayıt yalnızca gerçek warmup ve veri hazırsa ileri gözleme başlar; bekleyenler ve yeni ranklar ayrı sırada işlenir.
- `independent_forward_trials` aktif/bekleyen/sonuç durumlarını, `independent_forward_epochs` tamamlanan dönemleri saklar. Kayıt gününden sonraki tamamlanmış barlar sayılır. 90 bar, düşük işlem kanıtında 180/270 bar; yetersiz dönem mühürlenir ve yeni dönem kuyruğa alınır. Kaynak, maliyet, veri öneki, yayın takvimi ve motor doğrulanır. Veri yokluğu kazanç/zarar sayılmaz.
- `finite_catalog_per_asset`, `catalog_slots_visited`, `open_ended_lanes`, `sealed_epochs` alanlarını ayrı oku. Katalogların büyüklüğü tamamlanmış test sayısı değildir. Bu hat yalnızca araştırmadır; koşullu PAPER ve LIVE kararı vermez.


### PAPER veri ve bütünlük kurtarma kontrolü (2026-12-01)

- 1 Aralık panelindeki **9 aktif PAPER veri sorunu** BIST/Yahoo tamamlanmış günlük mum isteğinin boş indeksinden; **65 koşullu duruş** dondurulmuş motor/kaynak/maliyet kimliğinin uyuşmamasından kaynaklanıyordu. 65 kaydın da ileri gözlem barı sıfırdı.
- BIST: boş yanıt açık veri eksikliği olarak kaydedilir. Önce tam seans, sonra aynı Yahoo sembolünden 10 günlük ve son bir aylık günlük yanıt denenir. Geniş yanıt yalnız aynı tamamlanmış günlük seansı ve çakışan önceki OHLCV tutarlılığını doğrularsa kabul edilir. Çelişen fiyat, eksik seans veya tamamlanmamış bar kullanılmaz. Eski PAPER hash'leri değişmez.
- Koşullu PAPER: durdurulan adaylar ve bekleyen kurtarmalar öncelikli ayni-kaynak taramasına dahil edilir. Gözlemi olmayan uyumsuz motor/takvim kaydı eski epoch ve hash ile `native_paper_restarts` içinde mühürlenir. Özgün kimlik, politika, kaynak, merkezi kanıt ve bütün tarihsel/üç kronolojik kat/sermaye kurtarma kontrolleri yeniden doğrulanır. Geçen aday geleceğe dönük sıfır bar ile kaydedilir; geçmeyen gerekçesiyle kalır. Gerçek gözlemi olan bilinmeyen motor eski kaydı değiştirmez. Veri yoksa `conditional_recovery_waiting` durumu müdahale uyarısında görünür; başarısız test veya başarı değildir.
- [PAPER incident audit](../../actions/workflows/paper_incident_audit.yml): son hash-doğrulanmış panelden gerçek aktif sorunlar, koşullu duruş nedenleri, kurtarma sonuçları; ana araştırma tamamlandıktan sonra salt okunur kontrol. `research.conditional_paper.recovery_status_counts` ve `incident_recovery_outcomes` eski kayıtların yeni durumlarını gösterir. [Kalıcı panel ve checkpoint](../../releases/tag/research-state-v1). Alarm sayısını gizleyen bir filtre yoktur; mevcut PAPER/LIVE ve gerçek veri güvenlik kuralları değişmez.


### Coinbase PAPER kaynak revizyonu kurtarması

- Birden çok tamamlanmış gözlemi olan Coinbase PAPER kaydında fiyat geçmişi değişirse, mevcut uzun geçmiş ile farklı 90 günlük sayfalama kullanan tam sabit aralık karşılaştırılır. Eksik mum, tutarsızlık veya doğrulanamayan arşiv varsa PAPER ilerlemez.
- Sağlayıcının revizyonu iki istekte tutarlıysa eski epoch, cursor, orijinal SHA ve gözlem sonuçları mühürlenir. Aynı hipotez yeni tarihsel keşif/validasyon bloklarında, sabit maliyet, üç kronolojik bölüm, sermaye/toparlanma ve bağımsız yürütme kontrolünde yeniden sınanır; Superlab araştırma sözleşmesi yeniden çalışır. Başarılıysa yeni PAPER yalnız gelecekteki açılıştan, sıfır gözlemle başlar. Başarısızsa ret nedeni ve eski performans korunur. Arka arkaya revizyonlar yeniden başlatma kotasını tüketir.
- Panel, eski revizyon kayıtlarının sonucunu ve henüz kurtarılamayan PAPER kayıtlarını ayrı gösterir. Eski sekiz bar (veya herhangi bir ölçülmüş dönem) yeni döneme aktarılmaz. Alternatif borsanın fiyatları Coinbase'in yerine kullanılmaz.


## Araştırma kapsamı — ortak Superlab kontrolü

- [Native research Actions](../../actions/workflows/native_strategy_research.yml): `research_scope.json` teknik, temel/olay, hesaplama, yön, işlem, sentez, bağımsız doğrulama ve kapasite boyutlarını ayırır. `IMPLEMENTATION_PRESENT_NOT_TEST_PROOF` gerçek test sonucu değildir.
- Yerel veri yalnız kendi repo iş akışında; tek gerçek kaynak, sınırlı iş paketleri, mevcut guardian arşivi. PAPER ve LIVE onayından bağımsız.
- Mevcut kapsam motorları kendi katalog ve ileri kanıt kapılarıyla çalışmaya devam eder.
