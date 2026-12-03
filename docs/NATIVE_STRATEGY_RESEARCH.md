# eaverse — veri biriktirme, sınırlı araştırma ve ileri kanıt

Kaynak: Release research-state-v1 PAPER-panel ve eaverse keşif motoru.

Orijinal strateji mantığı: Tek/çoklu trend-momentum ve hacim/volatilite/haber olay sınıfları, maliyetli PAPER.

Kabul/araştırma koruması: Release panel yoksa sahte gözlem yaratma; PAPER geçişi mevcut 90-bar/8 trade kapısıyla.

Bu araştırma iş akışı, üretimdeki mevcut strateji, PAPER veya LIVE
kurallarını **değiştirmez**. Repo içindeki mevcut tarihli veri ve resmi
araştırma kayıtları üzerinden kaynağın orijinal durumunu toplar.
Kayıtlar aynı SHA ile yinelendiğinde yeni örnek sayılmaz. Kaynak zamanı
geri sarılırsa fail-closed; aynı kaynak zamanı düzeltilirse revision sayılır.
Her yeni gerçek kaynak kaydının parmak izi append-only
`research/strategy-mesh-evidence/observations/strategy_mesh/observations.jsonl`
zincirinde tutulur. Günlük cron ve manuel Actions çalıştırması ayrıca
JSON/Markdown raporu ve yalnız tasarım amaçlı hipotez kuyruğu üretir.

Kullanılan araştırma motoru: `evsayar33-oss/quant_superlab` pinned
`ff91e98054ff9979cba9797584c46c0f90d56b8f`.
Bu kod yalnız çalıştıran repo içinde çalışır; diğer repoya veri göndermez.

Özgün mantığı bozmamak için kombinasyonlar yalnız bu repo için
önceden belirlenmiş ve ekonomik anlamı olan özellik ailelerinden gelir.
Bunlar **backtest veya doğrulanmış strateji değildir**. Sıradaki
aşamada verisi yeterli bulunan adayların t-anında bilinen özellikleri,
negatif kontroller, walk-forward, masraf/likidite stresi, ayrık holdout
ve olgunlaşmış prospective trade kanıtı bağımsız olarak tamamlanacaktır.
Bunları geçmeden otomatik PAPER/LIVE terfisi yasaktır.

GitHub Actions → *Native data-first strategy research (NO ORDERS)* →
*Run workflow* ile manuel başlatılabilir. Araştırma defteri ve kanıt
branch'i, mevcut üretim dalı ve eski PAPER kanıt dallarından bağımsızdır.


## Ortak kapsam ve kaynak politikası

`research_scope.json` içinde 8 boyutun yerel uygulama parmak izi bulunur. Kodun varlığı tamamlanmış deney veya ACCEPT değildir. Ana strateji değişmez; eksik veya gözlenemeyen boyut açık kalır.
