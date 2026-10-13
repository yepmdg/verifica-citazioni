#!/bin/bash
# Verifica Citazioni: avvio su macOS con doppio clic.
# Al primo avvio prepara l'ambiente (1-3 minuti), poi apre l'app nel browser.

cd "$(dirname "$0")" || exit 1
APP_DIR="$(pwd)"
SUPPORT="$HOME/Library/Application Support/VerificaCitazioni"
VENV="$SUPPORT/venv"
STAMP="$VENV/.requirements"

say_step() { printf "\n\033[1m%s\033[0m\n" "$1"; }
fail() {
  printf "\n\033[31m%s\033[0m\n" "$1"
  printf "Premi Invio per chiudere questa finestra."
  read -r _
  exit 1
}

export PYTHONUNBUFFERED=1
printf "Verifica Citazioni\n==================\n"

# 1. Ambiente già pronto e aggiornato? Allora si parte subito.
if [ -x "$VENV/bin/python" ] && cmp -s "$APP_DIR/requirements.txt" "$STAMP"; then
  exec "$VENV/bin/python" "$APP_DIR/app.py"
fi

say_step "Primo avvio: preparo l'ambiente (serve solo la prima volta)..."
mkdir -p "$SUPPORT" || fail "Impossibile creare la cartella $SUPPORT"

# 2. Cerca un Python 3.11 o più recente già installato.
#    /usr/bin/python3 è escluso: su macOS è una versione vecchia o un invito a installare Xcode.
PY=""
for cand in python3.14 python3.13 python3.12 python3.11 \
            /opt/homebrew/bin/python3 /usr/local/bin/python3 \
            /Library/Frameworks/Python.framework/Versions/3.1[1-9]/bin/python3; do
  p="$(command -v "$cand" 2>/dev/null || true)"
  [ -n "$p" ] && [ "$p" != "/usr/bin/python3" ] || continue
  [ -n "$VERCIT_TEST_NO_PYTHON" ] && continue  # solo per test: simula un Mac senza Python
  if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$p"; break
  fi
done

# 3. Nessun Python adatto: scarica con curl (che usa i certificati di macOS, anche dietro
#    proxy aziendali) una build ufficiale e autonoma di Python 3.12 (python-build-standalone,
#    la stessa usata da uv) e la estrae in una cartella privata dell'app. Non serve la
#    password di amministratore e non tocca il resto del sistema.
PBS_TAG="20261009"
PBS_VER="3.12.15"
if [ -z "$PY" ]; then
  say_step "Python 3.11+ non trovato: scarico una copia privata di Python (circa 20 MB, solo per questa app)..."
  case "$(uname -m)" in
    arm64) ARCH="aarch64" ;;
    *) ARCH="x86_64" ;;
  esac
  URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/cpython-${PBS_VER}%2B${PBS_TAG}-${ARCH}-apple-darwin-install_only_stripped.tar.gz"
  rm -rf "$SUPPORT/python" && mkdir -p "$SUPPORT/python"
  curl -fL --progress-bar "$URL" -o "$SUPPORT/python.tar.gz" \
    || fail "Download di Python non riuscito: controlla la connessione, oppure installa Python da https://www.python.org/downloads/ e riavvia."
  tar -xzf "$SUPPORT/python.tar.gz" -C "$SUPPORT/python" || fail "Estrazione di Python non riuscita."
  rm -f "$SUPPORT/python.tar.gz"
  PY="$SUPPORT/python/python/bin/python3"
  "$PY" -c 'import sys; assert sys.version_info >= (3, 11)' 2>/dev/null || fail "La copia di Python scaricata non funziona su questo Mac."
fi

# Certificati attendibili del Mac (radici di sistema + portachiavi): così pip funziona anche
# dietro proxy aziendali che ri-firmano il traffico HTTPS.
CERTS="$SUPPORT/certificati.pem"
{
  security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain
  security find-certificate -a -p /Library/Keychains/System.keychain
  security find-certificate -a -p "$HOME/Library/Keychains/login.keychain-db"
} > "$CERTS" 2>/dev/null
if grep -q "BEGIN CERTIFICATE" "$CERTS"; then
  export PIP_CERT="$CERTS"
fi

rm -rf "$VENV"
say_step "Uso Python $("$PY" -c 'import platform; print(platform.python_version())')"
"$PY" -m venv "$VENV" || fail "Creazione dell'ambiente non riuscita."
say_step "Installo i componenti..."
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip \
  || fail "Installazione non riuscita: controlla la connessione a internet e riprova."
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt" \
  || fail "Installazione non riuscita: controlla la connessione a internet e riprova."

cp "$APP_DIR/requirements.txt" "$STAMP"
say_step "Pronto. Apro l'app nel browser..."
exec "$VENV/bin/python" "$APP_DIR/app.py"
