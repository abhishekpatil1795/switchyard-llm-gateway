"use strict";
const $ = (id) => document.getElementById(id);
const icon = (id) => '<svg aria-hidden="true"><use href="#' + id + '"/></svg>';
const modes = ["stream", "failover", "rate", "budget"];
const questions = ["gateway", "breaker", "redis"];
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
let traces,
  mode,
  trace,
  rows,
  duration,
  position,
  started,
  playing,
  raf,
  rawView = false;
let question = "gateway";
const play = $("toggle"),
  seek = $("seek");
const paths = [$("entry"), $("upper"), $("lower")];
const length = paths.map((p) => p.getTotalLength());
const pulses = paths.map((p, i) => {
  const dot = document.createElementNS("http://www.w3.org/2000/svg", "g");
  dot.innerHTML =
    '<circle r="9" filter="url(#blur)" fill="#56f1c2"/><circle r="4.5" fill="#afffe1"/>';
  $("packet").append(dot);
  return dot;
});
function pulse(i, t) {
  const dot = pulses[i];
  dot.style.display = t < 0 || t > 1 ? "none" : "";
  if (t < 0 || t > 1) return;
  const pt = paths[i].getPointAtLength(t * length[i]);
  dot.setAttribute("transform", "translate(" + pt.x + " " + pt.y + ")");
}
function setView(raw) {
  rawView = raw;
  $("raw").hidden = !raw;
  $("preview").hidden = raw;
  $("json").setAttribute("aria-pressed", raw);
  $("summary").setAttribute("aria-pressed", !raw);
}
function select(next, auto = true) {
  cancelAnimationFrame(raf);
  mode = next;
  const stream = mode === "stream",
    fail = mode === "failover",
    rate = mode === "rate";
  trace = traces[stream ? question : mode];
  rows = trace.rows;
  duration = fail ? 8000 : stream ? 5600 : 4500;
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.setAttribute("aria-pressed", b.dataset.mode === mode));
  $("clientLabel").textContent =
    rows.length === 1 ? "1 request" : rows.length + " requests";
  $("kind").textContent = stream ? "Ollama recording" : "Mock provider test";
  $("panelTitle").textContent = stream
    ? "Response"
    : fail
      ? "Failover log"
      : "Admission results";
  $("note").textContent =
    (stream
      ? "Recorded with Qwen3 4B Instruct via Ollama."
      : "Recorded gateway test with mocked providers.") +
    " Playback timing adjusted for clarity.";
  $("raw").textContent = JSON.stringify(trace, null, 2);
  $("raw").scrollTop = 0;
  const pane = $("preview");
  if (stream) {
    pane.innerHTML =
      '<label for="question" class="label">Prompt</label><select id="question">' +
      questions
        .map(
          (key, i) =>
            '<option value="' +
            key +
            '">' +
            [
              "What does an LLM gateway do?",
              "Explain a circuit breaker in software.",
              "Why use Redis for rate limiting?",
            ][i] +
            "</option>",
        )
        .join("") +
      '</select><div class="label model">' +
      icon("wave") +
      ' Ollama · Qwen3 4B</div><div id="answer"></div>';
    $("question").value = question;
    $("question").onchange = (e) => {
      question = e.target.value;
      select("stream");
      $("question").focus();
    };
  } else if (fail) {
    pane.innerHTML =
      '<h3>Four requests, four replies</h3><p>Ollama returns 503 three times. The circuit opens and the fourth call goes directly to DeepSeek.</p><div style="height:9px"></div>' +
      rows
        .map(
          (r, i) =>
            '<div class="attempt">#0' +
            (i + 1) +
            " <span>" +
            (r.upstream.length === 2 ? "Ollama 503" : "Bypassed") +
            "</span> → <b>DeepSeek " +
            r.status +
            "</b></div>",
        )
        .join("");
  } else {
    pane.innerHTML =
      (rate
        ? "<h3>64 requests hit one team</h3><p>Redis starts with 7 permits. With one new permit every 1,000 seconds, only the first 7 requests can pass.</p>"
        : "<h3>One budget, 64 requests</h3><p>Each call reserves 51 nUSD against a 255 nUSD team budget. PostgreSQL admits five calls before the balance runs out.</p>") +
      '<div class="matrix" aria-label="64 request outcomes ordered by completion">' +
      [...rows]
        .sort((a, b) => a.ms - b.ms)
        .map(
          (r) =>
            '<i data-state="' +
            (r.status === 200 ? "yes" : "no") +
            '" title="HTTP ' +
            r.status +
            " · " +
            r.ms +
            ' ms"></i>',
        )
        .join("") +
      '</div><div class="legend"><span id="pass"></span><span id="deny"></span></div>';
  }
  const stats = stream
    ? [
        ["HTTP status", "200 OK"],
        ["Total tokens", trace.ledger.tokens],
        [
          question === "gateway" ? "First text (cold)" : "First text",
          trace.chunks[0][0] + " ms",
        ],
      ]
    : fail
      ? [
          ["Completed", "4 of 4"],
          ["Primary errors", "3"],
          ["Circuit", "Open"],
        ]
      : rate
        ? [
            ["Admitted", "7"],
            ["HTTP 429", "57"],
            ["Burst limit", "7"],
          ]
        : [
            ["Spent", "255 nUSD"],
            ["HTTP 402", "59"],
            ["Held", "0 nUSD"],
          ];
  $("stats").innerHTML = stats
    .map(([k, v]) => "<div><span>" + k + "</span><b>" + v + "</b></div>")
    .join("");
  setView(rawView);
  pane.scrollTop = 0;
  play.disabled = false;
  position = auto && !reduce ? 0 : 1;
  if (position === 0) run();
  else stop();
}
function render() {
  const t = position,
    fail = mode === "failover",
    stream = mode === "stream";
  const attempt = fail ? Math.min(3, Math.floor(t * 4)) : 0;
  const step = fail ? t * 4 - attempt : t;
  const bypass = fail && attempt === 3;
  paths[0].setAttribute("class", "on");
  paths[1].setAttribute("class", fail ? "off" : "on");
  paths[2].setAttribute("class", fail ? "on" : "");
  $("primary").setAttribute("class", "server " + (fail ? "failed" : "active"));
  $("backup").setAttribute("class", "server " + (fail ? "active" : "muted"));
  $("primaryLabel").textContent = bypass
    ? "Bypassed"
    : fail
      ? "503 error"
      : "Primary";
  $("backupLabel").textContent = fail ? "Fallback" : "Standby";
  $("gatewayLabel").textContent = bypass
    ? "Circuit open"
    : fail
      ? "Attempt 0" + (attempt + 1)
      : stream
        ? "FastAPI gateway"
        : mode === "rate"
          ? "Redis bucket"
          : "Postgres hold";
  const u = stream ? Math.min(1, t * 4) : fail ? step : (t * 5) % 1;
  pulse(0, t === 1 ? -1 : u * 2);
  pulse(
    1,
    fail && !bypass && u >= 0.25
      ? (u - 0.25) * 3.7
      : fail || t === 1
        ? -1
        : stream && t > 0.25
          ? 1 - (((t - 0.25) * 5) % 1)
          : u * 2 - 1,
  );
  pulse(2, fail ? (u - 0.52) * 2.1 : -1);
  if (stream) {
    const n = Math.max(0, Math.min(1, (t - 0.23) / 0.69));
    $("answer").textContent =
      trace.chunks
        .slice(0, Math.ceil(trace.chunks.length * n))
        .map((x) => x[1])
        .join("") || (t < 0.23 ? "Routing request…" : "");
    $("answer").classList.toggle("typing", t < 0.93);
  } else if (fail) {
    document
      .querySelectorAll(".attempt")
      .forEach((el, i) => el.classList.toggle("waiting", i > attempt));
  } else {
    let ok = 0,
      denied = 0;
    document.querySelectorAll(".matrix i").forEach((el, i) => {
      el.className = i < Math.round(t * 64) ? el.dataset.state : "";
      if (el.className === "yes") ok++;
      if (el.className === "no") denied++;
    });
    $("pass").textContent = ok + " admitted";
    $("deny").textContent = denied + " blocked";
  }
  seek.value = Math.round(t * 1000);
  seek.style.setProperty("--pos", t * 100 + "%");
  $("elapsed").textContent =
    ((duration * t) / 1000).toFixed(1) +
    " / " +
    (duration / 1000).toFixed(1) +
    "s";
}
function controls() {
  play.innerHTML = playing
    ? icon("pause") + "Pause"
    : position >= 1
      ? icon("again") + "Replay"
      : icon("play") + "Play";
}
function tick(now) {
  if (!playing) return;
  position = Math.min(
    1,
    position +
      (Math.max(0, now - started) * Number($("speed").value)) / duration,
  );
  started = now;
  if (position === 1) {
    stop();
    return;
  }
  render();
  raf = requestAnimationFrame(tick);
}
function run() {
  if (position >= 1) position = 0;
  playing = true;
  started = performance.now();
  controls();
  render();
  raf = requestAnimationFrame(tick);
}
function stop() {
  playing = false;
  cancelAnimationFrame(raf);
  render();
  controls();
}
play.onclick = () => (playing ? stop() : run());
seek.oninput = () => {
  position = Number(seek.value) / 1000;
  stop();
};
$("json").onclick = () => setView(true);
$("summary").onclick = () => setView(false);
$("guide").onclick = () => {
  if (playing) stop();
  $("about").showModal();
};
$("dismiss").onclick = () => $("about").close();
$("about").onclick = (e) => {
  if (e.target === $("about") && !$("about").matches(":hover"))
    $("about").close();
};
const fromHash = () =>
  modes.includes(location.hash.slice(1)) ? location.hash.slice(1) : "stream";
fetch("traces.json")
  .then((r) => r.json())
  .then((data) => {
    traces = data;
    document.querySelectorAll("[data-mode]").forEach(
      (b) =>
        (b.onclick = () => {
          setView(false);
          history.replaceState(null, "", "#" + b.dataset.mode);
          select(b.dataset.mode);
          if (!b.closest("nav"))
            document
              .querySelector("nav")
              .scrollIntoView({ behavior: reduce ? "instant" : "smooth" });
        }),
    );
    window.onhashchange = () => select(fromHash());
    select(fromHash());
  })
  .catch(() => {
    $("preview").textContent =
      "The recording could not be loaded. Refresh to retry.";
  });
