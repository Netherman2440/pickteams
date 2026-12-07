# Wydanie web na Vercelu

Build jest zdefiniowany w repozytorium, nie w skrypcie zapisanym wyłącznie w panelu Vercela. `vercel.json` obsługuje projekt z katalogiem głównym repozytorium; `app/vercel.json` obsługuje projekt z katalogiem głównym `app/`. Oba uruchamiają router `app/tool/build_web_vercel.py` i publikują wyłącznie wynik `app/build/vercel-web`.

## Wymagania

- Flutter 3.47.9, dokładny framework `c197ca5199e9ee5661e865596c9c07294dfab51c`, taki sam jak w GitHub Actions.
- Production: `SUPABASE_URL` i `SUPABASE_ANON_KEY`. Preview: osobne `PICKTEAMS_PREVIEW_SUPABASE_URL` i `PICKTEAMS_PREVIEW_SUPABASE_ANON_KEY`, wyłącznie w zakresie Preview, dla zatwierdzonego nieprodukcyjnego backendu. Bez fallbacku do konfiguracji Production. Tylko klucz publishable lub JWT z rolą `anon`; klucze serwerowe są odrzucane.
- Numer wersji i builda w `app/pubspec.yaml`.

Nie zapisuj wartości konfiguracji do repozytorium, raportów ani logów. Skrypt przekazuje konfigurację kompilatorowi przez tymczasowy plik z uprawnieniami `0600`, poza katalogiem publikacji, i usuwa go również po nieudanej kompilacji.

Bez istniejącego SDK skrypt pobiera oficjalne archiwum, weryfikuje SHA-256 z metadanych wydania oraz dokładną wersję i rewizję frameworka. W CI i lokalnie można wskazać istniejący SDK przez `PICKTEAMS_FLUTTER_ROOT`; niezgodny SDK kończy build błędem. Instalacja zależności używa `--enforce-lockfile`. Kompilowany jest rzeczywisty `lib/main.dart`, nigdy fixture.

## Sprawdzenia przed scaleniem

Workflow `Main` uruchamia testy narzędzi Python, analizę Flutter, pełny zestaw testów native, osobny przebieg Chrome dla regresji auth — w tym test pomijany w przebiegu native — oraz skonfigurowany build web. Te same sprawdzenia uruchamiają się ponownie po pushu do `main`. Produkcyjne dane klienta są dostępne tylko w kroku kompilacji, nie w zadaniu testowym.

Preview Vercela musi przejść osobno. Zielone GitHub Actions nie dowodzą poprawnego buildu ani konfiguracji w Vercelu. Scalaj dopiero po sprawdzeniu obu wyników. Integracja Git Vercela publikuje produkcję po scaleniu do skonfigurowanej gałęzi produkcyjnej `main`.

## Preview admission and evidence

The router requires `VERCEL=1`, equal `VERCEL_ENV` and `VERCEL_TARGET_ENV` (preview or production), the exact GitHub repository, a full SHA equal to physical HEAD, and a valid branch. Preview requires a non-main branch and complete history. Local test dictionaries do not authenticate hosted identity.

Every preview resolves one open PR from the fixed public GitHub API using its exact branch, SHA, same-repository non-fork head/base and trusted `main` base. A supplied positive Vercel PR ID must match that evidence. An absent/empty ID may use the same evidence; malformed IDs fail closed. No credentials, redirects, retries or pagination are allowed. The bounded snapshot is read once before SDK installation. Later stages recheck the original provider context, index, physical source bytes/modes and checked provider controls. The current base-bound candidate descriptor policy is retained.

Preview emits the existing audited NONPROMOTABLE candidate envelope outside the publish directory. Only its hash-checked runnable payload and `/preview.json` are published. The receipt binds repository, branch, PR, base, full checkout SHA, tree, configuration digest, pinned SDK and all payload hashes. It sets `promotable=false` and `productionAccepted=false`. Preview never writes `/release.json`; it cannot authorize production or native promotion. Existing output directories fail admission. Do not restore them from a cache.

Verify the actual deployment's SHA and logs, then fetch `/preview.json`, `index.html` and `main.dart.js` through authorized access and compare their hashes. Open a fresh browser to check startup without backend writes. HTTP 302 to Vercel SSO is protection evidence only, not content, manifest or startup proof. If CLI inspection has no login, request read-only deployment/build-log access for `squads-web` or an owner-exported log for the exact deployment. Do not search for credentials or add a bypass. If the log reports missing preview inputs, the owner must set the two Preview-only names above for an approved non-production backend; do not copy production inputs or invent them.

## Safe merge disposition

Merging a feature to `main` automatically invokes both GitHub's production build and Vercel production integration. This is not permission for a public release. The unchanged `release_contract.py` descriptor and release allowlist reject the feature runtime and the new router/config/docs paths before SDK installation (when client configuration exists). A green preview cannot change that result. Keep the existing production deployment and aliases; expect production build denial after such a merge. Do not widen `RELEASE_FILES`, repin, bump a version, disable the release check, or deploy/alias production to make it green. A new public release needs separate release authorization and its own reviewed descriptor. If successful main production checks are a merge requirement, keep the PR draft until that separate decision; do not bypass it.

## Weryfikacja produkcji

Każdy zatwierdzony build produkcyjny zawiera publiczny `/release.json`: wersję, pełny commit, przypięty Flutter oraz SHA-256 `index.html` i `main.dart.js`. Manifest nie zawiera konfiguracji Supabase. Ma nagłówek `Cache-Control: no-store`.

Po wdrożeniu:

1. Sprawdź status produkcyjnego deploymentu i przypisany commit, nie tylko status preview.
2. Pobierz `/release.json` z domeny produkcyjnej. Porównaj commit ze scalonym `main` i wersję z `pubspec.yaml`.
3. Pobierz pliki wymienione w `files` i porównaj ich SHA-256 z manifestem.
4. Otwórz aplikację w świeżym kontekście przeglądarki na szerokim i wąskim ekranie. Sprawdź, że nie ma pustego widoku ani błędu startu. Nie wykonuj operacji zmieniających dane produkcyjne w ramach smoke testu.

Błąd preview lub niedostępne logi nie są podstawą do uznania konkretnej przyczyny awarii. Jeśli build nadal nie przechodzi po nadpisaniu konfiguracji z repozytorium, potrzebne są rzeczywiste logi Vercela lub dostęp operatora.
