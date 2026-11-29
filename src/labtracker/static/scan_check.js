// The scan check: a row whose value isn't a number can't be ticked until it
// is fixed, and the save button says how many rows will be saved. The server
// checks the same rules again, so this only saves a round trip.
(function () {
  const form = document.querySelector("form.scan-check");
  if (!form) return;
  const words = new Set((form.dataset.words || "").split(" "));
  const number = /^(<|>|<=|>=)?\d+(\.\d+)?$/;

  // Same rule as readable() in labtracker/readers/scan.py.
  function readable(value) {
    const v = value.trim();
    if (number.test(v)) return true;
    const parts = v.split(/\s+/).filter(Boolean);
    return parts.length > 0 && parts.every((t) => words.has(t.toUpperCase()));
  }

  const save = form.querySelector("button.save");
  const tally = form.querySelector(".tally");
  const dateTick = form.querySelector("input.date-tick");
  const ticks = Array.from(form.querySelectorAll('input.tick[name="confirm"]'));

  function update() {
    const done = ticks.filter((t) => t.checked && !t.disabled).length;
    const left = ticks.length - done;
    save.textContent = done ? `Save ${done} checked row${done === 1 ? "" : "s"}` : "Save checked rows";
    let text = `${done} of ${ticks.length} rows checked.`;
    if (left) text += ` The other ${left} would be left out.`;
    if (!dateTick.checked) text += " Tick the collection date to save.";
    tally.textContent = text;
  }

  form.querySelectorAll("input.field.v").forEach((input) => {
    const tick = document.getElementById(input.dataset.tick);
    input.addEventListener("input", () => {
      const ok = readable(input.value);
      tick.disabled = !ok;
      if (!ok) tick.checked = false;
      input.classList.toggle("bad", !ok);
      update();
    });
  });
  form.addEventListener("change", update);
  update();
})();
