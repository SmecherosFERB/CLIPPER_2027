# Clipper 2027

Pui un link de YouTube sau un video, primești cele mai bune momente ca clipuri verticale, cu subtitrări, titlu și descriere. Rulează pe calculatorul tău: fără abonament, fără watermark, fără limită de minute.

## Pornire

Ai nevoie de **Python 3.10 - 3.13** și **ffmpeg**.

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

3. Combină notele după tipul de conținut și după ponderile tale, apoi alege momente care nu se suprapun și nu repetă același subiect.

Scorul 0-99 compară momentele din același video. Nu este o garanție de vizualizări. Unde nu se vorbește (gaming, sport), alege după energie.

## Ce poți configura

- **Câte clipuri:** automat sau un număr fix, durată minimă și maximă, scor minim, varietate, interval din video, subiect căutat.
- **Încadrare:** 9:16, 4:5, 1:1, 16:9; urmărirea feței, doi vorbitori, cameră plus joc, imaginea întreagă cu fundal; benzile negre din sursă se taie singure.
- **Subtitrări:** 11 fonturi, 5 animații, culori, mărime, poziție, cuvinte importante colorate.
- **Montaj:** pauze și bâlbe scoase, viteză, zoom alternant.
- **Sunet și brand:** volum uniform, muzică de fundal, cenzură, logo, cont, bară de progres, marcaj `#ad`.

Orice combinație se salvează ca rețetă. După analiză poți corecta fiecare clip: muți capetele, tai video ștergând cuvinte, schimbi textul. Vezi rezultatul imediat, înainte de randare.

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

La trei zile, la pornire, `start.sh` și `start.bat` aduc ultima versiune yt-dlp, pentru că YouTube se schimbă des.

Folosește doar videouri pentru care ai drepturi sau permisiune.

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

Interfața compilată este inclusă în `clipper/static`, deci Node e necesar doar dacă modifici `web/`.

[Analiza pieței](docs/analiza-pietei.md) și [licențele componentelor incluse](clipper/assets/LICENTE.md).
