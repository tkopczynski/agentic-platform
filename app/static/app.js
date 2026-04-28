const textarea = document.getElementById('instructions');
const submit = document.getElementById('submit');
const response = document.getElementById('response');

textarea.addEventListener('input', () => {
  submit.disabled = textarea.value.trim().length === 0;
});

submit.addEventListener('click', async () => {
  const instructions = textarea.value;
  submit.disabled = true;
  response.textContent = 'Running...';
  try {
    const r = await fetch('/api/run', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ instructions }),
    });
    const text = await r.text();
    if (!r.ok) {
      response.textContent = `${r.status} ${r.statusText}\n${text}`;
      return;
    }
    try {
      response.textContent = JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      response.textContent = text;
    }
  } catch (e) {
    response.textContent = `Network error: ${e}`;
  } finally {
    submit.disabled = textarea.value.trim().length === 0;
  }
});
