const textarea = document.getElementById('instructions');
const submit = document.getElementById('submit');
const steps = document.getElementById('steps');
const download = document.getElementById('download');

textarea.addEventListener('input', () => {
  submit.disabled = textarea.value.trim().length === 0;
});

submit.addEventListener('click', async () => {
  const instructions = textarea.value;
  submit.disabled = true;
  steps.innerHTML = '';
  download.hidden = true;
  download.removeAttribute('href');
  try {
    const res = await fetch('/api/run', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ instructions }),
    });
    if (!res.ok) {
      const text = await res.text();
      appendError(`${res.status} ${res.statusText}\n${text}`);
      return;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) !== -1) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        const evt = parseFrame(frame);
        if (evt) handleEvent(evt);
      }
    }
  } catch (e) {
    appendError(`Network error: ${e}`);
  } finally {
    submit.disabled = textarea.value.trim().length === 0;
  }
});

function parseFrame(frame) {
  let event = '';
  const dataLines = [];
  for (const line of frame.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7);
    else if (line.startsWith('data: ')) dataLines.push(line.slice(6));
  }
  if (!event) return null;
  let data = {};
  try { data = JSON.parse(dataLines.join('\n')); } catch {}
  return { event, data };
}

function handleEvent({ event, data }) {
  switch (event) {
    case 'run_started':
      // run_id available as data.run_id; not displayed.
      break;
    case 'assistant_turn':
      appendAssistantTurn(data);
      break;
    case 'tool_results':
      appendToolResults(data);
      break;
    case 'run_finished':
      appendFinished(data);
      if (data.id) {
        download.href = `/api/results/${data.id}`;
        download.hidden = false;
      }
      break;
    case 'run_error':
      appendError(data.error || 'unknown error');
      break;
  }
}

function appendAssistantTurn(data) {
  const li = document.createElement('li');
  li.className = 'assistant_turn';
  li.appendChild(label(`Assistant turn ${data.index}`));
  if (data.text) {
    const t = document.createElement('div');
    t.className = 'text';
    t.textContent = data.text;
    li.appendChild(t);
  }
  for (const call of data.tool_uses || []) {
    li.appendChild(renderToolCall(call, 'tool call'));
  }
  for (const call of data.server_tool_uses || []) {
    li.appendChild(renderToolCall(call, 'server tool'));
  }
  steps.appendChild(li);
}

function renderToolCall(call, kindLabel) {
  const div = document.createElement('div');
  div.className = 'tool-call';
  const name = document.createElement('span');
  name.className = 'name';
  name.textContent = `${kindLabel}: ${call.name}`;
  div.appendChild(name);
  const pre = document.createElement('pre');
  pre.textContent = JSON.stringify(call.input, null, 2);
  div.appendChild(pre);
  return div;
}

function appendToolResults(data) {
  const li = document.createElement('li');
  li.className = 'tool_results';
  const anyError = (data.results || []).some((r) => r.is_error);
  if (anyError) li.classList.add('has-error');
  li.appendChild(label(`Tool results (turn ${data.index})`));
  for (const r of data.results || []) {
    const div = document.createElement('div');
    div.className = 'tool-result' + (r.is_error ? ' error' : '');
    div.textContent = `${r.is_error ? '[error]' : '[ok]'} ${r.content}`;
    li.appendChild(div);
  }
  steps.appendChild(li);
}

function appendFinished(data) {
  const li = document.createElement('li');
  li.className = 'run_finished';
  li.appendChild(label('Run finished'));
  if (data.output) {
    const t = document.createElement('div');
    t.className = 'text';
    t.textContent = data.output;
    li.appendChild(t);
  }
  steps.appendChild(li);
}

function appendError(message) {
  const li = document.createElement('li');
  li.className = 'run_error';
  li.appendChild(label('Run error'));
  const t = document.createElement('div');
  t.className = 'text';
  t.textContent = message;
  li.appendChild(t);
  steps.appendChild(li);
}

function label(text) {
  const div = document.createElement('div');
  div.className = 'label';
  div.textContent = text;
  return div;
}
