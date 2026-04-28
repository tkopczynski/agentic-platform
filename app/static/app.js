const textarea = document.getElementById('instructions');
const submit = document.getElementById('submit');
const response = document.getElementById('response');
const download = document.getElementById('download');

textarea.addEventListener('input', () => {
  submit.disabled = textarea.value.trim().length === 0;
});

submit.addEventListener('click', async () => {
  const instructions = textarea.value;
  submit.disabled = true;
  response.textContent = 'Running...';
  download.hidden = true;
  download.removeAttribute('href');
  try {
    const r = await fetch('/api/run', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ instructions }),
    });
    const text = await r.text();
    let json;
    try { json = JSON.parse(text); } catch {}
    if (!r.ok) {
      const detail = json && json.error ? json.error : text;
      response.textContent = `${r.status} ${r.statusText}\n${detail}`;
    } else {
      response.textContent = json && typeof json.output === 'string' ? json.output : text;
      if (json && json.id) {
        download.href = `/api/results/${json.id}`;
        download.hidden = false;
      }
    }
  } catch (e) {
    response.textContent = `Network error: ${e}`;
  } finally {
    submit.disabled = textarea.value.trim().length === 0;
  }
});
