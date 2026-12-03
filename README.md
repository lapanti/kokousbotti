# kokousbotti

Avaa Discordin forum-kanavalle postauksen jokaisesta seuratun toimielimen uudesta esityslistasta.
Postaus saa toimielimen tägin, tägää konfiguraatiossa nimetyt jäsenet ja sisältää deterministisen
briiffin [kuntapaatokset](https://github.com/lapanti/kuntapaatokset)-datasta. Kunta, puolue, Discord-
palvelin ja toimielimet tulevat kaikki konfiguraatiosta; repossa ei ole mitään yhden kunnan tai
ryhmän omaa.

- Postaus: toimielin ja päivä, linkki esityslistaan, `Varsinaiset jäsenet:` -tägit, pykälälista ja
  tausta. Pykälän alla kerrotaan selkokielellä, miksi siihen kannattaa katsoa: asiasta on äänestetty,
  siitä on jätetty eriävä mielipide, siinä mainitaan vähintään 100 000 €, tai aihepiiristä äänestetään
  usein. Tällaiset pykälät saavat 🔸:n. Taustassa ovat same-side-osuudet luettelona.
- **`full`-tila** (seurattavalla puolueella on edustus) tägää jäsenet, **`short`-tila** (ei edustusta)
  ei tägää ketään. Muuten postaukset ovat samanlaiset.
- Toimielin ilman tägiä ei saa postausta; ajo päättyy virheeseen `tagi_puuttuu`.

Äänestysluvut ovat raakoja JAA/EI/TYHJÄ-lukuja. Botti ei koskaan tulkitse, kuka oli "puolesta".

## Rakenne

| Moduuli | Tehtävä |
|---|---|
| `bot/upcoming.py` | hakee seurattujen toimielinten uudet kokoukset kuntapaatokset-paketin crawlerilla |
| `bot/caseno.py` | diaarinumero kohdan sivulta (uudet kokoukset) tai otsikosta ja osioista (historia) |
| `bot/related.py` | saman asian aiemmat käsittelyt: diaarinumerolla, muuten otsikon sanoilla |
| `bot/brief.py` | briiffi yhdelle esityslistalle |
| `bot/render.py`, `bot/discord.py` | Discord-viesti ja REST-kutsut |

kuntapaatokset ei tallenna diaarinumeroa. Historiassa se luetaan kohdan osioista, joista puuttuu
sivun otsake: osioista löytyy numero noin puolelle niistä kohdista, joille koko sivulta löytyisi.

## Paikallinen testi

Konfiguraatio ja token pidetään repon ulkopuolella:

```sh
mkdir -p ~/.config/kokousbotti && chmod 700 ~/.config/kokousbotti
cp config.example.json ~/.config/kokousbotti/config.json   # täytä kunta, puolue ja oikeat id:t
printf '%s' '<bot token>' > ~/.config/kokousbotti/token && chmod 600 ~/.config/kokousbotti/token
export PYTHONPATH=../kuntapaatokset
export KUNTAPAATOKSET_DATA="$PWD/data"   # historia tästä reposta, kuten CI:ssä
export DISCORD_BOT_TOKEN="$(cat ~/.config/kokousbotti/token)"
C=~/.config/kokousbotti/config.json

python -m bot tags --config $C                                   # forumin tägit ja id:t
python -m bot run --dry-run --config $C --meeting <kokouksen id> # tulosta viesti, älä postaa
python -m bot run --config $C --meeting <kokouksen id>           # postaa testiforumiin
python -m bot run --config $C                                    # oikea ajo: uudet esityslistat
```

Huomioita:

- Ketjun nimi on `<Toimielimen> kokous d.m.yyyy` (esim. `Kunnanhallituksen kokous 5.10.2026`).
  Oman nimen voi antaa konfiguraatiossa (`"thread_name": "Kuntakehityslautakunnan kokous"`).
  Ruotsinkielisille toimielimille nimi pitää antaa aina.
- Tuplapostaukset estetään kahdella tavalla. Ketju on jo olemassa, jos sillä on toimielimen tägi
  ja nimessä kokouksen päivä (`Kh 30.11.`, `Kuntakehitys to 19.11.`), tai jos sen nimi on sama
  kuin botin antama (kirjainkoko, vuosiluku ja etunollat ohitetaan). Kuivaharjoitus näyttää
  `thread_exists`-kentässä, löytyykö ketju jo, kun token on asetettu.
- Ajo ilman `--meeting`-parametria hakee sivut tyhjään väliaikaiseen välimuistiin ja kirjoittaa uudet
  esityslistat kuntapaatokset-checkoutin `data/`-kansioon. Historia (aiemmat käsittelyt,
  äänestysosuudet) luetaan samasta kansiosta.

## Data

Botin lukema päätöshistoria on tämän repon `data/<kunta>/`-kansiossa: `bodies.json`, valtuustokausien
`roster-*.json`-puoluekartat ja `meetings/`. Ne ovat julkisten pöytäkirjojen johdannaisia;
alkuperäiset asiakirjat ovat kunnan julkisia asiakirjoja. `SOURCE` kertoo, minkä kuntapaatokset-
version parseri datan kirjoitti.

- **CI** osoittaa `KUNTAPAATOKSET_DATA`-muuttujan tähän kansioon ja committaa ajossa hakemansa uudet
  kokoukset takaisin (`chore(data): meetings crawled <päivä>`).
- **Täydennys** kuntapaatokset-datasetistä (uusi kunta, parserimuutoksen jälkeinen `reparse`,
  esityslistan korvaava pöytäkirja): `scripts/sync-data.sh <kuntapaatokset-checkout> <kunta>`.

Id:t saa Discordista: Asetukset → Lisäasetukset → Kehittäjätila, sitten hiiren oikea → Kopioi ID.

## Discord-botti

Discord Developer Portal → New Application → Bot → Reset Token. Kutsu palvelimelle (OAuth2 → URL
Generator, scope `bot`) oikeuksin View Channels, Send Messages, Create Posts, Send Messages in
Threads, Read Message History. Botti käyttää vain REST-rajapintaa; gatewayta tai intenttejä ei tarvita.

## Konfiguraatio

Katso `bot/config.py` ja `config.example.json`. `municipality` on kuntapaatokset-konfiguraation
slug, `focus` puoluekoodi, ja `bodies`-avaimet ovat kuntapaatokset-datan toimielinkansioiden nimet.

### Läsnäolokysely

`full`-toimielimen postauksen perään botti lähettää kyselyn "Varsinaiset jäsenet: pääsettekö
kokoukseen?" (👍 Pääsen / 😢 En pääse), joka on auki kokouspäivän klo 12:een. Kun varsinainen
jäsen vastaa *En pääse*, botti pingaa varajäsenen vastauksena kyselyyn: "@varajäsen, @jäsen ei pääse
kokoukseen. Pääsetkö sinä? Vastaa yllä olevaan kyselyyn." Sama varajäsen pingataan vain kerran.

- Henkilökohtainen varajäsen: `"members": [{"id": "<jäsen>", "deputy": "<varajäsen>"}, …]`.
- Valtuusto: `"deputies": [<Discordissa olevat varavaltuutetut järjestyksessä>]` ja
  `"deputies_off_discord": ["<nimi>"]` niistä, jotka ovat listalla ennen heitä mutta eivät
  Discordissa. Jos *En pääse* -vastauksia on N, Discord-varavaltuutetuista N − (Discordin ulkopuoliset)
  kutsutaan varmasti ja seuraava ehkä ("Kutsu menee ensin: …"). Varavaltuutetun oma *En pääse*
  siirtää paikan seuraavalle; jos hänellä ei ollut varmaa paikkaa, Discordin ulkopuolinen ei pääse
  ja ehkä-kutsuttu saa varman kutsun.

`python -m bot polls` tekee vain kyselyt ja pingaukset (CI ajaa sen kerran tunnissa); `run` tekee
ne uusien postausten jälkeen.

## GitHub Actions

Secretit: `BOT_CONFIG` (konfiguraatio yhdellä rivillä) ja `DISCORD_BOT_TOKEN`. Loki on julkinen, joten
botti tulostaa vain lukumääriä. `--dry-run` ja `tags` kieltäytyvät toimimasta CI:ssä.

## Testit

```sh
PYTHONPATH=../kuntapaatokset python -m unittest discover -s tests
```

## Lisenssi

AGPL-3.0-or-later, ks. `LICENSE`.
