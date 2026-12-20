# Modbus Energy Meter — integrazione Home Assistant

[![Validate](https://github.com/GiuseppeP96/ha-modbus-energy-meter/actions/workflows/validate.yml/badge.svg)](https://github.com/GiuseppeP96/ha-modbus-energy-meter/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)

Integrazione per contatori di energia trifase **Modbus RTU** su RS485. Si sceglie il modello e l'indirizzo: l'integrazione crea i contatori di energia (compatibili con la dashboard Energia di Home Assistant), la potenza attiva istantanea e, dove previsto, i fattori di potenza per fase come diagnostica.

La conformità alla [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/) di Home Assistant fino al livello **Platinum** è documentata regola per regola in [`quality_scale.yaml`](custom_components/modbus_energy_meter/quality_scale.yaml).

**Non ancora collaudata su hardware reale.** Le mappe dei registri provengono dai manuali dei produttori: alla prima installazione confronta i valori con il display del contatore.

## Dispositivi supportati

| Modello | Misure | Fonte della mappa |
|---|---|---|
| Inepro **PRO380-Mod** (diretto e CT), bidirezionale | energia prelevata, energia ceduta, potenza attiva totale, fattore di potenza L1/L2/L3 | PRO380 user manual V2.185, appendice 3 |
| Inepro **PRO380-Mod (import only)**, per sottocontatori | energia attiva totale, potenza attiva totale, fattore di potenza L1/L2/L3 | PRO380 user manual V2.185, appendice 3 |
| ABB **DMTME** | energia attiva, potenza attiva totale | [M2M/DMTME communication protocol V2.1](https://library.e.abb.com/public/e6c772b77f044ec78e13566dc14b31fe/M2M-DMTME%20Modbus%20Protocol%202.1.pdf), scale verificate sul campo |

Il modello «import only» serve per i contatori intermedi, dove l'energia ceduta sarebbe sempre zero: legge l'energia attiva totale (0x6000) invece di prelevata e ceduta.

| Modello | Registri letti a ogni ciclo | Codifica |
|---|---|---|
| PRO380 | 0x5012–0x5031 (potenza, fattori di potenza), 0x600C–0x6019 (energie) | float 32 bit, word alta per prima |
| PRO380 (import only) | 0x5012–0x5031 (potenza, fattori di potenza), 0x6000–0x6001 (energia) | float 32 bit, word alta per prima |
| DMTME | 0x102E–0x103F (potenza, energia) | intero 32 bit senza segno, word alta per prima; energia in unità da 100 Wh, potenza in mW |

Un altro contatore con mappa nota si aggiunge con una voce in [`models.py`](custom_components/modbus_energy_meter/models.py): blocchi da leggere, indirizzo, codifica, scala e unità di ogni valore.

## Casi d'uso

- Dashboard **Energia** di Home Assistant: energia prelevata dalla rete e ceduta (PRO380), oppure consumo di una linea (DMTME).
- Automazioni sulla potenza istantanea: per esempio spegnere un carico quando il prelievo supera una soglia, o accenderlo quando c'è energia ceduta.
- Controllo dell'impianto: fattori di potenza per fase bassi segnalano carichi induttivi non compensati.
- Replica dei valori su un Home Assistant remoto tramite il mirror MQTT, senza VPN.

## Prerequisiti

- Home Assistant 2026.12.0 o successivo.
- Collegamento RS485: adattatore USB/seriale sull'host di Home Assistant, oppure un convertitore Ethernet/RS485 (Modbus TCP o RTU su TCP).
- Indirizzo Modbus, velocità e parità del contatore.

| Modello | Impostazioni di fabbrica |
|---|---|
| PRO380-Mod | indirizzo 1, 9600 baud, **8E1 (parità pari)** |
| DMTME | indirizzo e parametri da verificare sul menu del contatore («id Adr»); l'integrazione propone 9600 8N1 |

## Installazione

1. HACS → menu ⋮ → **Repository personalizzati** → `https://github.com/GiuseppeP96/ha-modbus-energy-meter`, categoria **Integrazione**.
2. Installa «Modbus Energy Meter» e riavvia Home Assistant.
3. **Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Modbus Energy Meter.**

In alternativa copia `custom_components/modbus_energy_meter` in `config/custom_components` e riavvia.

### Parametri di configurazione

| Campo | Descrizione |
|---|---|
| Nome | Nome del dispositivo in Home Assistant. |
| Modello | Determina registri e misure. |
| Indirizzo Modbus | Indirizzo del contatore, 1–247. |
| Tipo di connessione | `serial` (RS485 diretto), `tcp` (Modbus TCP) oppure `rtu_tcp` (frame RTU su TCP, tipico dei convertitori seriali). |
| Porta seriale, velocità, parità | Solo per `serial`. Velocità e parità propongono i valori di fabbrica del modello scelto. |
| Host, porta TCP | Solo per `tcp` e `rtu_tcp`: velocità e parità si impostano sul convertitore. |

Prima di creare la voce l'integrazione legge una volta il contatore, **senza scrivere nulla**. Se il contatore non risponde compare «impossibile comunicare»; se risponde ma rifiuta la lettura compare «verifica il modello». Lo stesso contatore (connessione e indirizzo) non può essere configurato due volte.

### Opzioni

**Impostazioni → Dispositivi e servizi → Modbus Energy Meter → Configura:**

- **Polling**: intervallo di lettura, 2–3600 s (predefinito 10 s).
- **Mirror MQTT**: vedi la sezione dedicata.

**Riconfigura** (menu ⋮ della voce) permette di cambiare nome, modello, indirizzo e connessione senza eliminare la voce.

## Entità e funzionamento

| Entità | Modelli | Unità | Note |
|---|---|---|---|
| Energia prelevata | PRO380 | kWh | registro «forward active energy», `total_increasing` |
| Energia ceduta | PRO380 | kWh | registro «reverse active energy», `total_increasing`; il segno viene tolto (vedi sotto) |
| Energia attiva | PRO380 (import only), DMTME | kWh | `total_increasing` |
| Potenza attiva | tutti | W | PRO380: negativa quando l'impianto cede energia. DMTME: sempre positiva |
| Fattore di potenza L1, L2, L3 | PRO380, PRO380 (import only) | — | diagnostica |

- **Energia ceduta con segno:** il PRO380, con la maggior parte dei «combination code», riporta l'energia ceduta come numero negativo (manuale, §7.11). L'integrazione ne usa il valore assoluto, perché la dashboard Energia richiede un contatore crescente.
- **Protezione dei contatori:** una lettura di energia più bassa della precedente viene scartata e registrata nel log, perché Home Assistant la interpreterebbe come un azzeramento e conterebbe di nuovo tutta l'energia nelle statistiche. Se il valore più basso si ripete per 3 letture consecutive (contatore sostituito o azzerato) viene accettato.
- **Aggiornamento dati:** PRO380 (entrambe le varianti) 2 richieste per ciclo, DMTME 1. Numero di serie e versione firmware del PRO380 vengono letti una volta all'avvio e compaiono nelle informazioni del dispositivo.
- **Linea condivisa:** contatori, collector di temperatura, schede relè Waveshare e gateway Aermec sulla stessa porta seriale o dietro lo stesso convertitore usano una sola connessione e si alternano richiesta per richiesta, anche se appartengono a integrazioni diverse.
- Un valore che il contatore riporta come non disponibile (per esempio un fattore di potenza senza corrente) rende non disponibile solo quel sensore. Se il contatore non risponde tutte le entità diventano non disponibili. L'evento viene registrato una volta nel log, e una volta al ritorno.
- Dopo 5 letture consecutive fallite compare una **riparazione** («non risponde» o «rifiuta la lettura»), che sparisce da sola alla prima lettura riuscita.
- **Diagnostica** scaricabile dal menu del dispositivo, con host, porta seriale, numero di serie e dati MQTT oscurati.

L'integrazione è in sola lettura e non fornisce azioni, condizioni o trigger propri: si usano quelli standard dei sensori.

## Esempi di automazione

Accendere uno scaldabagno quando si cede più di 1,5 kW per 5 minuti:

```yaml
automation:
  - alias: "Scaldabagno con energia ceduta"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.contatore_generale_potenza_attiva
        below: -1500
        for: "00:05:00"
    actions:
      - action: switch.turn_on
        target:
          entity_id: switch.quadro_rele_1
```

Avviso di prelievo elevato:

```yaml
automation:
  - alias: "Prelievo oltre 6 kW"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.contatore_generale_potenza_attiva
        above: 6000
        for: "00:02:00"
    actions:
      - action: notify.notify
        data:
          message: "Prelievo a {{ states('sensor.contatore_generale_potenza_attiva') }} W"
```

## Mirror MQTT per un Home Assistant remoto (opzionale)

Da Opzioni → «Mirror MQTT» l'integrazione pubblica le proprie entità su un broker MQTT con TLS. Il funzionamento e i campi sono gli stessi delle altre integrazioni ([dettagli nel README del temperature collector](https://github.com/GiuseppeP96/ha-temperature-collector#mirror-mqtt-per-un-home-assistant-remoto-opzionale)). Tutti i sensori vengono replicati, con classe ed unità: nel cloud i contatori di energia si possono usare direttamente nella dashboard Energia.

## Limitazioni note

- **ABB DMTME, scale:** il protocollo ABB indica l'energia in «Wh × 100» e la potenza in W. Le installazioni sul campo mostrano invece energia in unità da 100 Wh e potenza in mW, e l'integrazione usa queste scale.
- **PRO380-CT:** i valori letti sono quelli riportati dal contatore con il rapporto CT impostato sul contatore stesso; l'integrazione non applica alcun rapporto.
- **Parità su una linea condivisa:** tutti i dispositivi della stessa linea devono avere velocità e parità uguali, e vale l'impostazione della prima voce caricata. Le altre integrazioni (collector, relè Waveshare, Aermec) usano 8N1: su una linea in comune imposta il PRO380 a parità «none» dal suo menu (§7.14).
- Configurazione del contatore (indirizzo, velocità, tariffe, azzeramenti) non modificabile dall'integrazione.
- I contatori non sono rilevabili automaticamente: indirizzo e connessione vanno inseriti a mano.

## Risoluzione dei problemi

| Sintomo | Cosa controllare |
|---|---|
| «Impossibile comunicare» | Porta seriale, velocità, **parità** (il PRO380 di fabbrica è pari), indirizzo, fili A/B invertiti. Il manuale del PRO380 consiglia una resistenza da 120 Ω tra i morsetti 22 e 23 sul lato contatore. |
| «Verifica il modello» / riparazione «rifiuta la lettura» | Modello errato o indirizzo usato da un altro dispositivo. Usa **Riconfigura**. |
| Energia ceduta sempre 0 | Combination code del PRO380 impostato su «C-10» (manuale §7.11), oppure impianto senza produzione. |
| Nel log «went back … reading ignored» | Il contatore ha riportato un'energia inferiore alla precedente; se si ripete per 3 letture il nuovo valore viene accettato. |

Per segnalare un problema allega la diagnostica e il log con:

```yaml
logger:
  logs:
    custom_components.modbus_energy_meter: debug
    pymodbus: info
```

## Rimozione

1. **Impostazioni → Dispositivi e servizi → Modbus Energy Meter →** menu ⋮ della voce **→ Elimina.** Le statistiche già registrate restano nel database. Se il mirror MQTT è attivo, le entità vengono rimosse anche dall'Home Assistant remoto.
2. Per disinstallare il codice: HACS → Modbus Energy Meter → **Rimuovi**, poi riavvia Home Assistant.

## Sviluppo

```sh
pip install -r requirements_test.txt
python -m mypy custom_components
python -m pytest --cov=custom_components/modbus_energy_meter
```

`modbus_line.py` e `cloud_mqtt.py` sono copie di [ha-shared](https://github.com/GiuseppeP96/ha-shared): si modificano lì e si copiano con `sync.sh`. La CI verifica che le copie siano identiche.
