# Clipper 2027

Pui un link de YouTube sau un video, primești cele mai bune momente ca clipuri verticale, cu subtitrări, titlu și descriere. Rulează pe calculatorul tău: fără abonament, fără watermark, fără limită de minute.

![Pagina de start: linkul, rețetele și previzualizarea](docs/ecran.webp)

## Pornire

Ai nevoie de **Python 3.12 - 3.14** și **ffmpeg** (7 sau mai nou, dacă se poate). Pe Mac: `brew install ffmpeg-full`, fiindcă varianta simplă din Homebrew nu mai poate pune subtitrări. Imaginea Docker le aduce pe amândouă: ffmpeg 9.1, pe o bază Debian stabilă cu Python 3.13.

**macOS și Linux**

```bash
./start.sh
```

**Windows**: dublu clic pe `start.bat`.

**Docker**

```bash
docker compose up --build
```

Aplicația se deschide la <http://localhost:8027>. Prima pornire instalează dependențele, iar primul video descarcă modelele de transcriere (pentru română, aproape 2 GB). Ca să le ai dinainte:

```bash
./start.sh --fetch-models
```

## Cum alege clipurile

1. Transcrie vorbirea și găsește propozițiile complete, ca un clip să nu înceapă sau să se termine la mijloc de idee.
2. Dă fiecărui fragment cinci note:

| Semnal | Ce măsoară |
|---|---|
| Cârlig | cât de tare prind primele secunde: întrebări, cifre, afirmații puternice |
| Cursivitate | dacă începe și se termină clar și are ritm |
| Valoare | informații concrete, emoție, cuvinte rare față de restul videoului |
| Energie | voce, râsete, aplauze, mișcare |
| Audiență | porțiunile cele mai revăzute pe YouTube, când linkul le are |

3. Scade nota clipurilor cu porțiuni moarte la mijloc și a celor cu reclame sau îndemnuri la abonare.
4. Combină notele după tipul de conținut și după ponderile tale, apoi alege momente care nu se suprapun și nu repetă același subiect.
5. Așază începutul și sfârșitul în pauza reală din sunet. Când scoate pauzele, ascultă și sunetul, nu doar transcrierea, ca să nu taie vorba cuiva.

Scorul 0-99 compară momentele din același video. Nu este o garanție de vizualizări. Unde nu se vorbește (gaming, sport), alege după energie.

## Ce poți configura

- **Câte clipuri:** automat sau un număr fix, durată minimă și maximă, lungime preferată, scor minim, varietate, intro și final sărite, subiecte căutate și ocolite, cât contează fiecare semnal.
- **Încadrare:** 9:16, 4:5, 1:1, 16:9; urmărirea feței, doi vorbitori, cameră plus joc, imaginea întreagă cu fundal; benzile negre din sursă se taie singure.
- **Culoare:** șapte stiluri și reglaje pentru luminozitate, contrast, saturație, temperatură, claritate.
- **Subtitrări:** 10 stiluri, 11 fonturi, 5 animații, culori, mărime, poziție, spațiere, unul sau două rânduri, cuvinte importante colorate.
- **Montaj:** pauze și bâlbe scoase, viteză, zoom alternant, stingere la final.
- **Sunet:** zgomot redus, voce mai clară, volum adus la nivelul ales (rețele sociale, podcast, TV), muzică de fundal, cenzură cu lista ta de cuvinte.
- **Marcă:** logo, cont, bară de progres, marcaj `#ad`.
- **Export:** H.264, HEVC sau AV1, calitate, numele fișierelor, subtitrări SRT și textul postării în arhivă.

Orice combinație se salvează ca rețetă și se poate muta pe alt calculator cu un fișier. După analiză poți corecta fiecare clip: muți capetele, tai video ștergând cuvinte, schimbi textul. Vezi rezultatul imediat, înainte de randare, inclusiv ce ar acoperi butoanele din TikTok, Reels și Shorts.

## AI (opțional)

Fără AI totul funcționează cu algoritmul local. Cu AI, un model citește transcrierea, alege după sens și scrie titluri mai bune. Se pornește din **Setări**:

- **Claude**, cu cheie introdusă în Setări sau cu autentificarea de pe calculator:

  ```bash
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

- **Orice server compatibil OpenAI**, inclusiv local (Ollama, LM Studio).

Se trimite doar text (transcrierea și titlul videoului), niciodată imaginea sau sunetul.

## YouTube cere autentificare?

Uneori YouTube răspunde că vrea să confirme că nu ești robot. În **Setări** alege browserul în care ești conectat la YouTube sau încarcă un fișier `cookies.txt`. Altfel, descarcă videoul și trage-l în aplicație.

În fiecare zi, în fundal, aplicația aduce ultima versiune yt-dlp, pentru că YouTube se schimbă des. O verifică înainte să o folosească.

Folosește doar videouri pentru care ai drepturi sau permisiune.

## Când ceva nu merge

Aplicația repară singură ce poate și spune pe înțeles ce nu poate:

- **S-a oprit în timpul lucrului** (curent, actualizare, repornire): la pornire continuă de unde a rămas. Dacă același video o oprește de mai multe ori, nu mai insistă și îți spune.
- **Memorie puțină:** are nevoie de cam 1 GB liber; recomandat 4 GB. Sub atât folosește un model de transcriere mai mic și lucrează pe rând. Dacă nu ajunge nici așa, primești un mesaj, nu o cădere.
- **Disc plin:** te anunță din timp, iar aplicația pornește și atunci, ca să poți șterge din **Setări, Spațiu pe disc**. Un video de o oră are nevoie de cam 3 GB.
- **Fișiere stricate:** proiectele, modelele și setările deteriorate se recuperează sau se descarcă din nou.

Pentru orice altceva, **Setări, Diagnostic** arată starea și un raport de copiat, fără parole sau chei. Verificarea completă a instalării:

```bash
./start.sh --check
```

În Docker:

```bash
docker compose exec clipper python -m clipper --check
```

## Acces din rețea

Implicit, aplicația răspunde doar pe calculatorul tău. Pentru telefon sau alt calculator setează o parolă:

```bash
CLIPPER_PASSWORD=parola-ta ./start.sh --host 0.0.0.0
```

| Variabilă | Rol |
|---|---|
| `CLIPPER_DATA` | unde se țin proiectele (implicit `./data`) |
| `CLIPPER_MODELS` | unde se țin modelele |
| `CLIPPER_PASSWORD` | parola de acces |

## Dezvoltare

```bash
.venv/bin/pip install -e ".[dev]" && .venv/bin/python -m pytest
```

```bash
cd web && npm install && npm run build
```

Versiunile exacte sunt fixate în `requirements.lock`, ca instalarea să iasă la fel oriunde. Aducerea lor la zi:

```bash
uv pip compile pyproject.toml --universal --python-version 3.12 --upgrade --generate-hashes -o requirements.lock
```

Interfața compilată este inclusă în `clipper/static`, deci Node e necesar doar dacă modifici `web/`.

[Analiza pieței](docs/analiza-pietei.md) și [licențele componentelor incluse](clipper/assets/LICENTE.md).
