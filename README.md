# Modbus Energy Meter — integrazione Home Assistant

[![Validate](https://github.com/GiuseppeP96/ha-modbus-energy-meter/actions/workflows/validate.yml/badge.svg)](https://github.com/GiuseppeP96/ha-modbus-energy-meter/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)

Integrazione per contatori di energia trifase **Modbus RTU** su RS485. Si sceglie il modello e l'indirizzo: l'integrazione crea i contatori di energia (compatibili con la dashboard Energia di Home Assistant), la potenza attiva istantanea e, dove previsto, i fattori di potenza per fase come diagnostica.

La conformità alla [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/) di Home Assistant fino al livello **Platinum** è documentata regola per regola in [`quality_scale.yaml`](custom_components/modbus_energy_meter/quality_scale.yaml).

**Collaudata sul campo** con Inepro PRO380-Mod e ABB DMTME. Le mappe dei registri provengono dai manuali dei produttori: alla prima installazione conviene comunque confrontare i valori con il display del contatore.

## Dispositivi supportati

| Modello | Contatori di energia | Fonte della mappa |
|---|---|---|
| Inepro **PRO380-Mod** (diretto e CT) | a scelta: **prelevata e ceduta** (contatore generale con produzione) oppure **totale** (sottocontatore) | PRO380 user manual V2.185, appendice 3 |
| ABB **DMTME** | energia attiva | [M2M/DMTME communication protocol V2.1](https://library.e.abb.com/public/e6c772b77f044ec78e13566dc14b31fe/M2M-DMTME%20Modbus%20Protocol%202.1.pdf), scale verificate sul campo |

### Misure disponibili

| Misura | PRO380 | DMTME | Registro PRO380 | Registro DMTME |
|---|---|---|---|---|
| Energia prelevata (kWh) | ✓ profilo «prelevata e ceduta» | — | 0x600C | — |
| Energia ceduta (kWh) | ✓ profilo «prelevata e ceduta» | — | 0x6018 | — |
| Energia attiva (kWh) | ✓ profilo «totale» | ✓ | 0x6000 | 0x103E |
| Potenza attiva totale (kW) | ✓ | ✓ | 0x5012 | 0x102E |
| Fattore di potenza L1, L2, L3 | ✓ diagnostica | ○ diagnostica | 0x502C–0x5031 | 0x1018–0x101D |
| Potenza attiva L1, L2, L3 (kW) | ○ | ○ | 0x5014–0x5019 | 0x1030–0x1035 |
| Tensione L1, L2, L3 (V) | ○ | ○ | 0x5002–0x5007 | 0x1002–0x1007 |
| Corrente L1, L2, L3 (A) | ✓ diagnostica | ○ diagnostica | 0x500C–0x5011 | 0x1010–0x1015 |
| Frequenza (Hz) | ○ | ○ | 0x5008 | 0x1046 |
| Potenza reattiva totale (kvar) | ○ | ○ | 0x501A | 0x1036 |
| Potenza apparente totale (kVA) | ○ | ○ | 0x5022 | 0x1026 |

Sul PRO380 il fattore di potenza è quello che il display chiama anche cos φ: il contatore non ne fornisce uno separato.

✓ abilitata per impostazione predefinita, ○ disponibile ma disabilitata: si abilita da Impostazioni → Entità. I registri di una misura disabilitata **non vengono letti**: abilitandola, l'integrazione si ricarica e da quel momento la legge.

Le potenze sono in kW, kvar e kVA. Codifiche: PRO380 float 32 bit, già in kW. DMTME interi 32 bit senza segno (fattori di potenza con segno, × 0,001), energia in unità da 100 Wh; potenze in W, correnti in mA e frequenza in mHz convertite in kW, A e Hz. Word alta per prima in entrambi.

### Aggiungere un contatore

Un contatore con mappa nota si aggiunge con una voce in [`models.py`](custom_components/modbus_energy_meter/models.py), senza toccare il resto del codice. Per ogni misura si indicano indirizzo, codifica (float o intero 32 bit, con o senza segno), scala, unità, se è abilitata per impostazione predefinita e, se serve, a quale profilo appartiene. Si dichiarano poi gli intervalli di registri documentati e il numero massimo di registri per richiesta. Le richieste vengono pianificate da sole a partire dalle misure abilitate: misure vicine finiscono nella stessa richiesta, e non si legge mai fuori dagli intervalli documentati.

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
| Contatori di energia | Solo PRO380: «prelevata e ceduta» (due contatori, per il generale con produzione) oppure «totale» (un contatore, per i sottocontatori). Si può cambiare in seguito con Riconfigura: i sensori del profilo precedente vengono rimossi, le statistiche già registrate restano. |
| Tipo di connessione | `serial` (RS485 diretto), `tcp` (Modbus TCP) oppure `rtu_tcp` (frame RTU su TCP, tipico dei convertitori seriali). |
| Porta seriale, velocità, parità | Solo per `serial`. Velocità e parità propongono i valori di fabbrica del modello scelto. |
| Host, porta TCP | Solo per `tcp` e `rtu_tcp`: velocità e parità si impostano sul convertitore. |

Prima di creare la voce l'integrazione legge una volta il contatore, **senza scrivere nulla**. Se il contatore non risponde compare «impossibile comunicare»; se risponde ma rifiuta la lettura compare «verifica il modello». Lo stesso contatore (connessione e indirizzo) non può essere configurato due volte.

### Opzioni

**Impostazioni → Dispositivi e servizi → Modbus Energy Meter → Configura:**

- **Polling**: intervallo di lettura, 2–3600 s (predefinito 10 s).
- **Mirror MQTT**: vedi la sezione dedicata.

**Riconfigura** (menu ⋮ della voce) permette di cambiare nome, modello, contatori di energia, indirizzo e connessione senza eliminare la voce.

## Entità e funzionamento

- **Potenza attiva:** sul PRO380 è negativa quando l'impianto cede energia; sul DMTME è sempre positiva.
- **Energia ceduta con segno:** il PRO380, con la maggior parte dei «combination code», riporta l'energia ceduta come numero negativo (manuale, §7.11). L'integrazione ne usa il valore assoluto, perché la dashboard Energia richiede un contatore crescente.
- **Protezione dei contatori:** una lettura di energia più bassa della precedente viene scartata e registrata nel log, perché Home Assistant la interpreterebbe come un azzeramento e conterebbe di nuovo tutta l'energia nelle statistiche. Se il valore più basso si ripete per 3 letture consecutive (contatore sostituito o azzerato) viene accettato.
- **Aggiornamento dati:** con le misure predefinite il PRO380 richiede 2 letture per ciclo e il DMTME 1; abilitando altre misure se ne aggiungono al massimo altre 1–2. Numero di serie e versione firmware del PRO380 vengono letti una volta all'avvio e compaiono nelle informazioni del dispositivo.
- **Linea condivisa:** contatori, collector di temperatura, schede relè Waveshare e gateway Aermec sulla stessa porta seriale o dietro lo stesso convertitore usano una sola connessione e si alternano richiesta per richiesta, anche se appartengono a integrazioni diverse.
- Un valore che il contatore riporta come non disponibile (per esempio un fattore di potenza senza corrente) rende non disponibile solo quel sensore. Se il contatore non risponde tutte le entità diventano non disponibili. L'evento viene registrato una volta nel log, e una volta al ritorno.
- Dopo 5 letture consecutive fallite compare una **riparazione** («non risponde» o «rifiuta la lettura»), che sparisce da sola alla prima lettura riuscita.
- **Diagnostica** scaricabile dal menu del dispositivo, con host, porta seriale, numero di serie e dati MQTT oscurati.

L'integrazione è in sola lettura e non fornisce azioni, condizioni o trigger propri: si usano quelli standard dei sensori.

## Esempi di automazione

Accendere uno scaldabagno quando si cede più di 1,5 kW per 5 minuti (la potenza è negativa quando si cede):

```yaml
automation:
  - alias: "Scaldabagno con energia ceduta"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.contatore_generale_potenza_attiva
        below: -1.5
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
        above: 6
        for: "00:02:00"
    actions:
      - action: notify.notify
        data:
          message: "Prelievo a {{ states('sensor.contatore_generale_potenza_attiva') }} kW"
```

## Mirror MQTT per un Home Assistant remoto (opzionale)

Da Opzioni → «Mirror MQTT» l'integrazione pubblica le proprie entità su un broker MQTT con TLS. Il funzionamento e i campi sono gli stessi delle altre integrazioni ([dettagli nel README del temperature collector](https://github.com/GiuseppeP96/ha-temperature-collector#mirror-mqtt-per-un-home-assistant-remoto-opzionale)). I sensori abilitati vengono replicati con classe e unità: nel cloud i contatori di energia si possono usare direttamente nella dashboard Energia. Fattori di potenza e correnti sono entità di diagnostica: vengono replicati solo attivando «Replica le entità di diagnostica» nelle opzioni MQTT, e disattivandola vengono rimossi dal broker.

## Limitazioni note

- **ABB DMTME, energia:** il protocollo ABB scrive «Wh × 100»; le installazioni sul campo confermano unità da 100 Wh (valore × 0,1 = kWh).
- **PRO380-CT:** i valori letti sono quelli riportati dal contatore con il rapporto CT impostato sul contatore stesso; l'integrazione non applica alcun rapporto.
- **Parità su una linea condivisa:** tutti i dispositivi della stessa linea devono avere velocità e parità uguali, e vale l'impostazione della prima voce caricata. Le altre integrazioni (collector, relè Waveshare, Aermec) usano 8N1: su una linea in comune imposta il PRO380 a parità «none» dal suo menu (§7.14).
- Configurazione del contatore (indirizzo, velocità, tariffe, azzeramenti) non modificabile dall'integrazione.
- I contatori non sono rilevabili automaticamente: indirizzo e connessione vanno inseriti a mano.

## Risoluzione dei problemi

| Sintomo | Cosa controllare |
|---|---|
| «Impossibile comunicare» | Porta seriale, velocità, **parità** (il PRO380 di fabbrica è pari), indirizzo, fili A/B invertiti. Il manuale del PRO380 consiglia una resistenza da 120 Ω tra i morsetti 22 e 23 sul lato contatore. |
| «Verifica il modello» / riparazione «rifiuta la lettura» | Modello errato o indirizzo usato da un altro dispositivo. Usa **Riconfigura**. |
| Energia ceduta sempre 0 | Contatore senza produzione: usa il profilo «totale» con Riconfigura. Oppure combination code del PRO380 impostato su «C-10» (manuale §7.11). |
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
