# Verifica citazioni

Piccola app per Mac che legge un atto (Word, PDF, RTF, ODT o testo incollato), trova le norme e
le sentenze citate e controlla che esistano davvero sulle banche dati pubbliche ufficiali.

- Nessun account, nessuna password, nessun abbonamento.
- Nessuna intelligenza artificiale: il controllo è fatto con regole fisse sugli estremi
  (numero, anno, sezione, data).
- Il documento resta sul computer. In rete vanno solo le ricerche degli estremi sulle fonti
  pubbliche.

L'app ha due schede:

- **Verifica citazioni**: carichi un atto e controlla una per una le citazioni.
- **Ricerca**: ricerca libera per parole, come in una banca dati giuridica, con filtri per
  fonte, anno, sezione della Cassazione e sede (Consiglio di Stato, C.G.A.R.S., singoli TAR).
  Ogni risultato mostra estremi, data e il passo in cui compaiono le parole cercate; il testo
  integrale si legge nell'app. Se scrivi gli estremi di una norma (art. 2043 c.c.) compare
  anche il testo vigente dell'articolo.

## Cosa controlla

| Citazione | Esempio | Fonte |
|---|---|---|
| Norme statali, articolo per articolo | art. 2043 c.c., art. 5 l. 241/1990, art. 117, comma 2, Cost. | Normattiva |
| Corte costituzionale | Corte cost., sent. n. 242/2019 | Open data della Corte (archivio completo dal 1956) |
| Corte di cassazione | Cass. civ., sez. III, 12 marzo 2021, n. 6789 | SentenzeWeb (ricerca pubblica della Cassazione) |
| Consiglio di Stato, C.G.A.R.S., TAR | Cons. Stato, sez. IV, n. 5268/2026; TAR Lazio, Roma, n. 2695/2021 | Giustizia amministrativa |

Ogni citazione riceve un esito:

- **Verificata**: la fonte conferma gli estremi.
- **Da controllare**: esiste, ma qualche dettaglio (data, sezione, sentenza/ordinanza) non coincide
  o è ambiguo. La nota spiega cosa.
- **Non trovata**: la fonte non la contiene (per le norme: l'articolo non esiste in quell'atto).
- **Non verificabile**: fonte non raggiungibile o estremi incompleti: da controllare a mano.

Non coperti: giudici ordinari di merito (Tribunali, Corti d'appello), massime e dottrina,
leggi regionali. SentenzeWeb non contiene tutto l'archivio della Cassazione: una sentenza
"non trovata" lì va ricontrollata su una banca dati completa.

## Ricerca rispetto a una banca dati a pagamento (es. DeJure)

La scheda Ricerca usa solo fonti pubbliche, quindi non dà gli stessi risultati di DeJure:

- ci sono i testi integrali ufficiali di Cassazione, Corte costituzionale, Consiglio di Stato,
  C.G.A.R.S. e TAR, e il testo vigente delle norme statali;
- mancano massime redazionali e note, giudici di merito, dottrina, riviste e leggi regionali;
- SentenzeWeb contiene soprattutto le decisioni della Cassazione degli ultimi anni;
- il portale della giustizia amministrativa restituisce i 60 provvedimenti più recenti per
  ricerca, e il filtro per anno agisce solo su quelli;
- l'ordine "per pertinenza" è calcolato da ciascuna fonte.

## Installazione (una volta sola)

Serve un Mac con macOS 12 o più recente e la connessione a internet.

1. Copia la cartella `verifica-citazioni` dove preferisci (per esempio in Documenti).
2. Fai doppio clic su **Avvia Verifica Citazioni.command**.
3. La prima volta macOS potrebbe bloccarlo perché il file non viene dall'App Store:
   - apri **Impostazioni di Sistema > Privacy e sicurezza**, scorri in basso e premi
     **Apri comunque** accanto a "Avvia Verifica Citazioni";
   - in alternativa: apri l'app **Terminale**, scrivi `bash ` (con lo spazio), trascina il file
     `Avvia Verifica Citazioni.command` nella finestra e premi Invio.
4. Al primo avvio si apre una finestra del Terminale che prepara tutto (1-3 minuti, più circa
   un minuto per scaricare l'archivio della Corte costituzionale). Se sul Mac non c'è un Python
   recente, l'app ne scarica una copia privata (circa 20 MB): non serve installare nulla a mano
   né la password di amministratore. Dalla seconda volta l'app si apre in pochi secondi.

## Uso

1. Doppio clic su **Avvia Verifica Citazioni.command**: si apre la pagina dell'app nel browser.
2. Trascina il documento nel riquadro (oppure fai clic per sceglierlo), o incolla il testo.
3. Premi **Verifica citazioni**: la barra mostra l'avanzamento.
4. Clicca sui riquadri colorati per filtrare (per esempio solo "Non trovata").
5. **Scarica report (HTML)** per conservare o inviare il risultato; **Scarica tabella** apre il
   risultato in Excel.
6. Per chiudere: **Chiudi app** in fondo alla pagina, oppure chiudi la finestra del Terminale.

In alto a destra c'è lo stato delle fonti: un pallino rosso indica una fonte non raggiungibile
da quella rete in quel momento (le relative citazioni risulteranno "non verificabili").

## Aggiornamento delle fonti

- Normattiva, Cassazione e Giustizia amministrativa sono interrogate in tempo reale a ogni
  verifica, quindi sono sempre aggiornate. All'apertura l'app svuota la propria cache dei testi
  di legge.
- L'archivio della Corte costituzionale è scaricato sul Mac dagli open data della Corte. A ogni
  apertura, se ha più di 7 giorni, l'app lo aggiorna in background (circa un minuto); nel
  frattempo si può già lavorare. La data dell'ultimo aggiornamento è indicata in alto a destra.

## Problemi frequenti

- **"Nessuna citazione riconosciuta"**: il PDF potrebbe essere una scansione senza testo.
  Serve prima l'OCR (per esempio con Anteprima o Adobe Acrobat).
- **File Pages**: esportalo in Word o PDF (Archivio > Esporta).
- **Cassazione "non verificabile"**: alcune reti aziendali bloccano il sito
  italgiure.giustizia.it. Prova da un'altra rete.
- **Reinstallare da zero**: cancella la cartella
  `~/Library/Application Support/VerificaCitazioni` e riavvia.

## Disinstallazione

Cancella la cartella `verifica-citazioni` e le cartelle
`~/Library/Application Support/VerificaCitazioni` e `~/.matematic`.

## Uso da Terminale (facoltativo)

```bash
"$HOME/Library/Application Support/VerificaCitazioni/venv/bin/python" app.py atto.docx -o report.html
```

## Crediti

Le interrogazioni alle fonti usano la libreria open source
[it-eli-mcp](https://github.com/matematicsolutions/it-eli-mcp) (licenza Apache-2.0). I testi
normativi e giurisprudenziali appartengono alle rispettive fonti pubbliche.
