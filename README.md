# kokousbotti

Discord-botti, joka avaa forum-kanavalle postauksen jokaisesta seuratun kunnallisen toimielimen
uudesta esityslistasta. Postaus sisältää lyhyen, deterministisen briiffin (ei kielimallia) siitä,
mitkä pykälät kannattaa lukea ja miten samoista asioista on aiemmin päätetty. Data tulee
[kuntapaatokset](https://github.com/lapanti/kuntapaatokset)-projektista, joka hakee ja jäsentää kuntien
julkiset esityslistat ja pöytäkirjat.

## Mihin tätä voi käyttää

Botista on hyötyä ryhmälle, joka seuraa yhden kunnan päätöksentekoa ja keskustelee siitä Discordissa.
Tällainen ryhmä voi olla esimerkiksi valtuustoryhmä, puolueen paikallisyhdistys, lautakuntien jäsenten
ja varajäsenten verkosto, kansalaisjärjestö tai paikallistoimittajat.

- **Jokainen kokous saa oman ketjun** heti, kun esityslista on julkaistu. Keskustelu pysyy
  järjestyksessä, ja ketjut löytyvät toimielimen tägillä.
- **Briiffi** listaa pykälät ja merkitsee 🔸:llä ne, joita kannattaa katsoa. Syy kerrotaan
  selkokielellä: asiasta on äänestetty, siitä on jätetty eriävä mielipide, siinä mainitaan vähintään
  100 000 €, tai sen aihepiiristä äänestetään usein. Taustaosiossa näkyvät saman asian aiemmat
  käsittelyt ja se, kuinka usein seurattava puolue on äänestänyt samalla puolella kuin muut puolueet.
  Salassa pidettävä pykälä, jolla ei ole julkista asiasivua, näkyy listalla 🔒:llä otsikkonsa
  kanssa, eikä se putoa pois pitkästäkään listasta.
- **`full`-tila** tägää toimielimen varsinaiset jäsenet ja lisää ketjuun läsnäolokyselyn. Kun joku
  vastaa, ettei pääse, botti pyytää varajäsentä paikalle. **`short`-tila** on tarkoitettu
  toimielimille, joissa ryhmällä ei ole edustusta. Postaus on silloin samanlainen, mutta ketään ei
  tägätä.

Botti ei tulkitse äänestyksiä. Äänestysluvut ovat raakoja JAA/EI/TYHJÄ-lukuja, ja botti ei koskaan
päättele, kuka oli jonkin asian "puolesta".

Koodissa ei ole mitään yhteen kuntaan, puolueeseen tai Discord-palvelimeen sidottua. Kunta, puolue,
palvelin, kanava ja toimielimet tulevat kaikki konfiguraatiosta, joka pidetään repon ulkopuolella.
Repon `data/`-kansiossa on yhden kunnan päätöshistoria valmiina. Oman kunnan historian saa sen
tilalle `scripts/sync-data.sh`-skriptillä (ks. [Data](#data)).

## Käyttöönotto

### 1. Esivaatimukset

- Python 3.12.
- [kuntapaatokset](https://github.com/lapanti/kuntapaatokset)-repon checkout tämän repon vieressä
  (`../kuntapaatokset`). Kunnallasi pitää olla siellä konfiguraatio
  `config/municipalities/<kunta>.yaml`. Jos sitä ei ole, lisää kunta ensin kuntapaatokset-projektiin.
- Discord-palvelin, jolla sinulla on Manage Server -oikeus.

```sh
pip install -r requirements.txt
```

### 2. Discord-sovellus ja botti

1. Discord Developer Portal → New Application → Bot → Reset Token. Tallenna token heti, sillä
   portaali ei näytä sitä uudelleen.
2. OAuth2 → URL Generator: scope `bot`, oikeudet **View Channels**, **Send Messages**,
   **Create Posts**, **Send Messages in Threads**, **Read Message History** ja **Create Polls**.
   Avaa linkki ja kutsu botti palvelimelle.
3. Botti käyttää vain REST-rajapintaa. Gatewayta tai privileged intentejä ei tarvita.

### 3. Forum-kanava ja tägit

Luo forum-kanava ja sille yksi tägi jokaista seurattavaa toimielintä kohti (esim. *Kunnanhallitus*,
*Valtuusto*). Toimielin, jolla ei ole tägiä, ei saa postausta, ja ajo päättyy virheeseen
`tagi_puuttuu`.

Id:t saa Discordista näin: Asetukset → Lisäasetukset → Kehittäjätila päälle, sitten hiiren oikea
palvelimen, kanavan tai käyttäjän kohdalla → Kopioi ID. Tägien id:t saa `tags`-komennolla (alla).

### 4. Paikallinen konfiguraatio ja testi

Konfiguraatio ja token pidetään aina repon ulkopuolella:

```sh
mkdir -p ~/.config/kokousbotti && chmod 700 ~/.config/kokousbotti
cp config.example.json ~/.config/kokousbotti/config.json   # täytä kunta, puolue ja id:t
printf '%s' '<bot token>' > ~/.config/kokousbotti/token && chmod 600 ~/.config/kokousbotti/token
export PYTHONPATH=../kuntapaatokset
export KUNTAPAATOKSET_DATA="$PWD/data"   # historia tästä reposta, kuten CI:ssä
export DISCORD_BOT_TOKEN="$(cat ~/.config/kokousbotti/token)"
C=~/.config/kokousbotti/config.json

python -m bot tags --config $C                                   # forumin tägit ja niiden id:t
python -m bot run --dry-run --config $C --meeting <kokouksen id> # tulosta viesti, älä postaa
python -m bot run --config $C --meeting <kokouksen id>           # postaa (kokeile testiforumiin)
python -m bot polls --dry-run --config $C                        # näytä kyselyt ja pingaukset
python -m bot run --config $C                                    # oikea ajo: uudet esityslistat
```

Kokouksen id on kuntapaatokset-datan kokous-id, esim. tiedostonimi kansiossa
`data/<kunta>/meetings/<toimielin>/`. Valitse tuleva kokous: menneistä kokouksista on tallessa vain
osa kentistä (ks. [Data](#data)), joten niiden viestistä puuttuu tietoja, kuten euromäärät. Kun kokeilet ensimmäistä kertaa, luo erillinen testiforumi
tai -palvelin. Botti ei postaa samaa kokousta kahdesti, joten testipostaus oikeaan forumiin estäisi
myöhemmin varsinaisen postauksen.

Paluuarvot: 0 = onnistui, 1 = ajo epäonnistui (Discord-virhe, kokousta ei levyllä, laskureissa
virheitä), 2 = asetusvirhe (konfiguraatio, puuttuva `DISCORD_BOT_TOKEN`, `--dry-run` CI:ssä).
Token tarkistetaan ennen crawlia, joten `run` ilman tokenia ei hae mitään eikä kirjoita `data/`-hakemistoon.

### 5. Oman kunnan data

Korvaa repon mukana tuleva data oman kuntasi historialla (ks. [Data](#data)):

```sh
scripts/sync-data.sh ../kuntapaatokset <kunta>
git rm -r data/<vanha kunta>   # jos haluat poistaa mukana tulleen datan
```

### 6. Ajastus GitHub Actionsissa

1. Forkkaa tai kopioi repo omaan GitHub-tiliisi. GitHub ei aja forkin ajastettuja työnkulkuja
   ennen kuin otat ne käyttöön Actions-välilehdeltä.
2. Lisää secretit (Settings → Secrets and variables → Actions):
   - `BOT_CONFIG`: konfiguraatio **yhdellä rivillä**. GitHub peittää monirivisen secretin lokista
     rivi kerrallaan, mikä ei ole luotettavaa.
   - `DISCORD_BOT_TOKEN`: botin token.
   - `HEALTHCHECK_URL` (valinnainen): valvontapalvelun ping-osoite, ks. alla.
3. Käynnistä `poll`-työnkulku kerran käsin (Run workflow) ja tarkista loki.

Ajastus (`.github/workflows/poll.yml`, kellonajat UTC):

- `run` neljästi päivässä: hakee uudet esityslistat, postaa ne ja committaa haetut kokoukset
  `data/`-kansioon (`chore(data): meetings crawled <päivä>`).
- `polls` kerran tunnissa: läsnäolokyselyt ja varajäsenten pingaukset. Ei hae mitään.
- Käsin (Run workflow) tai ulkoisesta ajastimesta `workflow_dispatch`-syötteellä `mode`: `run`
  (oletus) tai `polls`. GitHubin oma ajastus ei ole käynnistänyt tässä repossa yhtään ajoa.
- `keepalive.yml` kerran kuussa: GitHub poistaa julkisen repon ajastetut työnkulut käytöstä 60
  päivän hiljaiselon jälkeen, ja keepalive ottaa `poll`-työnkulun uudelleen käyttöön.

Valvonta: GitHub ilmoittaa epäonnistuneesta ajosta, mutta ei ajosta, joka jäi kokonaan
käynnistymättä (esim. ulkoisen ajastimen token vanheni). Siksi `poll` lähettää lopuksi pingin
`HEALTHCHECK_URL`-osoitteeseen: onnistuneesta ajosta osoitteeseen sellaisenaan, epäonnistuneesta
perään `/fail`. Esimerkiksi [healthchecks.io](https://healthchecks.io):ssa luo tarkistus, jonka
jakso on 1 tunti ja armonaika 1 tunti (`polls` ajetaan tunneittain), ja kopioi sen ping-osoite
secretiksi. Palvelu hälyttää sekä `/fail`-pingistä että pingin puuttumisesta. Ilman secretiä
askel ohitetaan.

Actions-loki on julkisessa repossa julkinen. Botti tulostaa siksi vain lukumääriä ja virhetyyppejä,
ja `--dry-run` sekä `tags` kieltäytyvät toimimasta CI:ssä.

## Konfiguraatio

Esimerkki on tiedostossa `config.example.json`, ja tarkka kuvaus `bot/config.py`:n alussa.

| Avain | Merkitys |
|---|---|
| `municipality` | kuntapaatokset-konfiguraation slug (`config/municipalities/<slug>.yaml`) |
| `guild_id`, `forum_id` | Discord-palvelimen ja forum-kanavan id:t |
| `focus` | puoluekoodi kuntapaatokset-datan muodossa; briiffin same-side-osuudet lasketaan tälle puolueelle |
| `bodies` | seurattavat toimielimet; avain on toimielimen kansion nimi kuntapaatokset-datassa |
| `bodies.*.tag` | forumin tägin id |
| `bodies.*.mode` | `full` (jäsenet tägätään, kysely) tai `short` (ei tägäyksiä) |
| `bodies.*.members` | varsinaisten jäsenten Discord-käyttäjäid:t, tai `{"id": …, "deputy": …}` |
| `bodies.*.deputies`, `deputies_off_discord` | valtuuston kaltainen järjestyksessä kutsuttava varajäsenlista (ks. alla) |
| `bodies.*.thread_name` | ketjun nimen alku; oletus on toimielimen nimi genetiivissä + "kokous" |

Ketjun nimi on `<Toimielimen> kokous d.m.yyyy` (esim. `Kunnanhallituksen kokous 5.10.2026`).
Ruotsinkielisille ja muille toimielimille, joiden nimeä botti ei osaa taivuttaa, `thread_name`
pitää antaa.

### Tuplapostausten esto

Botti ei pidä tilatiedostoa. Kokousta pidetään jo postattuna, jos forumissa on ketju, jolla on
toimielimen tägi ja jonka nimessä on kokouksen päivä (esim. käsin tehty `Hallitus 5.10.`), tai ketju,
jonka nimi on sama kuin botin antama (kirjainkoko, vuosiluku ja etunollat ohitetaan). Ihmisten
itse avaamat ketjut lasketaan siis mukaan. Kuivaharjoituksen `thread_exists`-kenttä kertoo,
löytyykö ketju jo, kun token on asetettu.

### Läsnäolokysely

`full`-toimielimen postauksen perään botti lähettää kyselyn "Varsinaiset jäsenet: pääsettekö
kokoukseen?" (👍 Pääsen / 😢 En pääse), joka on auki kokouspäivän klo 12:een. Kun varsinainen
jäsen vastaa *En pääse*, botti pingaa varajäsenen vastauksena kyselyyn. Sama varajäsen pingataan
vain kerran, ja tila luetaan ketjusta itsestään.

- **Henkilökohtainen varajäsen:** `"members": [{"id": "<jäsen>", "deputy": "<varajäsen>"}, …]`.
- **Järjestyksessä kutsuttavat varajäsenet** (valtuusto): `"deputies": [<Discordissa olevat
  varavaltuutetut järjestyksessä>]` ja `"deputies_off_discord": ["<nimi>"]` niistä, jotka ovat
  listalla ennen heitä mutta eivät ole Discordissa. Jos *En pääse* -vastauksia on N,
  Discord-varavaltuutetuista N − (Discordin ulkopuoliset) kutsutaan varmasti ja seuraava ehkä
  ("Kutsu menee ensin: …"). Varavaltuutetun oma *En pääse* siirtää paikan seuraavalle.

## Data

Botin lukema päätöshistoria on kansiossa `data/<kunta>/`: `bodies.json`, valtuustokausien
`roster-*.json`-puoluekartat ja `meetings/`. Ne ovat julkisten pöytäkirjojen johdannaisia, ja
alkuperäiset asiakirjat ovat kunnan julkisia asiakirjoja. `SOURCE` kertoo, millä kuntapaatokset-
versiolla data on jäsennetty. Version pitää vastata sitä parseria, jota botti ajaa, joten CI
hakee kuntapaatokset-repon juuritiedoston `KUNTAPAATOKSET_REF` nimeämästä commitista.
Testityönkulku ajetaan lisäksi viikoittain kuntapaatokset-repon uusinta versiota vastaan.

Historiassa on vain ne kentät, jotka botti lukee: otsikko, päätös, diaarinumero, linkki,
äänestysluvut puolueittain, esitysten tekijät, aloitteen tiedot ja eriävän mielipiteen jättäneiden
puolueet. Asiatekstejä, liiteluetteloita ja äänestäjien nimiä ei tallenneta. `python -m bot trim
data/<kunta>` karsii muut kentät, ja sekä CI että `sync-data.sh` ajavat sen. Tuleva esityslista
säilyy kokonaisena kokouspäivään asti, jotta epäonnistunut postaus voidaan yrittää uudelleen.
`data/<kunta>/EXCLUDE` luettelee toimielimet, joita ei tallenneta (kansion nimi, yksi per rivi).
Niitä ei voi seurata konfiguraatiossa.

- **CI** osoittaa `KUNTAPAATOKSET_DATA`-muuttujan tähän kansioon ja committaa ajossa hakemansa uudet
  kokoukset takaisin karsittuina.
- **Täydennys** kuntapaatokset-datasetistä tehdään komennolla
  `scripts/sync-data.sh <kuntapaatokset-checkout> <kunta>`. Se päivittää myös
  `KUNTAPAATOKSET_REF`-tiedoston ja kieltäytyy, jos checkoutin commitia ei ole pushattu. Sitä tarvitaan, kun otetaan käyttöön
  uusi kunta, kun data on jäsennetty uudelleen parserimuutoksen jälkeen (`reparse`) tai kun
  pöytäkirja korvaa esityslistan.

kuntapaatokset ei tallenna diaarinumeroa. Historiaan se luetaan karsinnan yhteydessä kohdan
osioista, joista puuttuu sivun otsake. Osioista löytyy numero noin puolelle niistä kohdista, joille koko sivulta löytyisi.

## Jatkokehitys

### Rakenne

| Moduuli | Tehtävä |
|---|---|
| `bot/__main__.py` | komennot `run`, `polls`, `tags` ja `trim`; ajon kulku ja tuplapostausten esto |
| `bot/config.py` | `BOT_CONFIG`-konfiguraation jäsennys ja tarkistus |
| `bot/upcoming.py` | seurattujen toimielinten uudet kokoukset kuntapaatokset-crawlerilla |
| `bot/caseno.py` | diaarinumero kohdan sivulta (uudet kokoukset) tai otsikosta ja osioista (historia) |
| `bot/related.py` | saman asian aiemmat käsittelyt: diaarinumerolla, muuten otsikon sanoilla |
| `bot/brief.py` | briiffi yhdelle esityslistalle: 🔸-perusteet ja same-side-osuudet |
| `bot/trim.py` | `data/`-kansion karsinta botin lukemiin kenttiin (`trim`-komento) |
| `bot/render.py` | Discord-viesti, ketjun nimi ja tuplapostausavaimet |
| `bot/attendance.py` | läsnäolokysely ja varajäsenten pingauslogiikka |
| `bot/discord.py` | minimaalinen Discord REST -asiakas |
| `bot/log.py` | botin ainoa tulostuskanava: lukumäärät ja virhetyypit |

### Testit

```sh
pip install -r requirements-dev.txt
PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests
ruff check bot tests
ruff format --check bot tests
MYPYPATH=../kuntapaatokset mypy
shellcheck scripts/*.sh
```

Testit eivät tarvitse verkkoa eivätkä Discord-tokenia. Discord-asiakas ja HTTP-haku korvataan
testeissä valeoliolla. Testit lukevat vain keksittyä `tests/fixtures/data`-aineistoa, eivät
tämän repon `data/`-hakemistoa, jota CI päivittää. `.github/workflows/test.yml` ajaa samat
tarkistukset jokaisessa pull requestissa.

### Säännöt

- **Julkinen loki.** Kaikki tulostus kulkee `bot/log.py`:n kautta, ja lokiin menee vain lukumääriä,
  HTTP-statuksia ja poikkeusten tyyppinimiä. Lokiin ei saa koskaan päätyä nimiä, Discord-id:itä,
  kokousten otsikoita, viestien sisältöä tai API-virheiden runkoja. `--dry-run` ja `tags` pysyvät
  kiellettyinä CI:ssä.
- **Ei oikeaa konfiguraatiota repoon.** Esimerkeissä ja testeissä käytetään keksittyjä id:itä
  (kuten `config.example.json`:ssa), ei oikeita palvelimen, kanavan, tägien tai käyttäjien
  tunnisteita eikä nimiä.
- **Ei tulkintaa.** Briiffi raportoi lukuja ja tosiasioita. Se ei päättele kenenkään kantaa.
- **Ei tilaa.** Tila (postatut ketjut, kyselyt, pingaukset) luetaan Discordista, jotta uusintaajo
  ei koskaan tuplaa mitään.
- Commit-viestit noudattavat [Conventional Commits](https://www.conventionalcommits.org/) -muotoa
  (`feat(render): …`, `fix(attendance): …`).

## Lisenssi

Copyright © 2026 Lauri Lavanti. Lisenssi on [GNU AGPL 3.0 tai uudempi](LICENSE)
(`AGPL-3.0-or-later`), ja sitä täydentää kreditointiehto, joka on kirjattu tiedostoon [NOTICE](NOTICE).

Käytännössä:

- Koodia saa käyttää, muokata ja jakaa vapaasti, myös omassa ryhmässä tai järjestössä.
- **Muokattu versio pitää julkaista samalla lisenssillä avoimena lähdekoodina.** Tämä koskee myös
  sitä, joka ajaa muokattua bottia palveluna muille (esim. Discord-palvelimella) jakamatta itse
  ohjelmaa. AGPL:n 13. kohdan mukaan sen käyttäjille on silloin tarjottava lähdekoodi.
- **Tekijä pitää kreditoida.** Jokaisessa kopiossa ja muokatussa versiossa on säilytettävä
  tekijänoikeusmerkinnät, `NOTICE`-tiedosto ja maininta "kokousbotti by Lauri Lavanti
  (https://github.com/lapanti/kokousbotti)" näkyvällä paikalla, esim. README:ssä. Kreditointiehto
  on AGPL:n 7(b)-kohdan mukainen lisäehto.
- `data/`-kansion aineisto on johdettu kunnan julkisista asiakirjoista, eikä edellä mainittu
  tekijänoikeus koske sitä.
