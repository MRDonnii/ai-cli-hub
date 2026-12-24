// Et sidepanel kan ikke selv vise browserens spørgsmål om mikrofonen. Det kan en fane, og svaret gælder så også panelet.
const say = document.getElementById('say'), again = document.getElementById('again');
async function ask() {
  again.hidden = true;
  try {
    (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach((t) => t.stop());
    say.textContent = 'Tak. Tryk på mikrofonen i panelet, og tal.';
    setTimeout(() => close(), 1200);
  } catch (e) {
    say.textContent = /NotFound/.test(e.name) ? 'Computeren har ingen mikrofon.'
      : 'Browseren fik ikke lov. Tryk på ikonet til venstre for adressen, og tillad mikrofonen. På en Mac skal browseren også være slået til i Systemindstillinger → Anonymitet & sikkerhed → Mikrofon.';
    again.hidden = false;
  }
}
again.onclick = ask;
ask();
