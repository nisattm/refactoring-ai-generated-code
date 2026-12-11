# Koşu takip tablosu (Hafta 7)

Kaynak: `results/experiments/runs.csv`. Pilot koşular `pilot/` altında, bu tabloda yok.

| Koşu | Yaklaşım | Tekrar | Analizdeki rolü | Hesap | Başlangıç penceresi % | Başladı | Bitti | Süre (sa) | Sonuç | Geçerli | Modül (geçen/toplam) | Held-out regresyon | Çağrı | USD | Not |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| m01 | multiagent |  | Analizde yok (24 Kasım denemesi) | exp-4 | 0.0 | 2026-11-24 18:56 | 2026-11-24 18:57 | 0.0 | invalid | false |  |  | 1 | 0.00 | call returned an error: Not logged in · Please run /login api_error success; no  |
| m01b | multiagent |  | Analizde yok (24 Kasım denemesi) | exp-4 | 0.0 | 2026-11-24 19:10 | 2026-11-24 19:10 | 0.0 | invalid | false |  |  | 1 | 0.00 | call returned an error: Not logged in · Please run /login api_error success; no  |
| m01c | multiagent |  | Analizde yok (24 Kasım denemesi) | exp-4 | 9.0 | 2026-11-24 19:25 | 2026-11-24 20:18 | 0.9 | invalid | false |  |  | 1 | 6.11 | the refactoring subagent used Bash (not one of its tools) |
| m01c | multiagent |  | Analizde yok (24 Kasım denemesi) | exp-4 | 9.0 | 2026-11-24 19:25 | 2026-11-24 22:06 | 2.7 | success | true |  | 0 | 1 | 6.11 | rejudged with --rejudge-run under the shell rule of 24 November 2026 (read-only  |
| sm01 | single | 1 | Geçersiz (ağ hatası) | exp-1 | 9.0 | 2026-12-03 18:31 | 2026-12-03 23:49 | 5.3 | invalid | false | 15/29 |  | 16 | 8.83 | call returned an error: API Error: Can't reach the API server — check your inter |
| sm01b | single | 1 | Analizde yok (eski prompt) | exp-1 | 0.0 | 2026-12-04 04:35 | 2026-12-04 11:39 | 7.1 | success | true | 29/29 | 0 | 29 | 14.78 |  |
| sm02 | single | 1 | Ana (Single) | exp-1 | 0.0 | 2026-12-05 04:15 | 2026-12-05 08:50 | 4.6 | success | true | 29/29 | 0 | 29 | 12.60 |  |
| sm03 | single | 2 | Single aralığı | exp-1 | 0.0 | 2026-12-05 17:15 | 2026-12-05 21:51 | 4.6 | success | true | 29/29 | 0 | 29 | 13.04 |  |
| sm04 | single | 3 | Single aralığı | exp-1 | 2.0 | 2026-12-06 02:05 | 2026-12-06 07:09 | 5.1 | success | true | 29/29 | 0 | 29 | 12.83 |  |
| mm03 | multiagent | 1 | Ana (Multi-Agent) | nisa-max | 2.0 | 2026-12-06 16:46 | 2026-12-07 12:09 | 19.4 | success | true | 29/29 | 0 | 30 | 33.16 |  |
| sm05 | single | 4 | Single aralığı | exp-1 | 0.0 | 2026-12-06 22:55 | 2026-12-07 03:31 | 4.6 | failed | true | 29/29 | 1 | 29 | 12.64 | 1 test regression(s) |
| im01 | iterative | 1 | Ana (Iterative) | exp-2 | 0.0 | 2026-12-07 19:04 | 2026-12-08 12:56 | 17.9 | success | true | 29/29 | 0 | 58 | 15.43 |  |
