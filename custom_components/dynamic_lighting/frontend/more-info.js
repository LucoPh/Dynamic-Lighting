/*
 * Adds an "Auto" button to the window that opens when you tap a light.
 *
 * Home Assistant has no official way to do this, so it is added to the window
 * after Home Assistant has drawn it. Everything here is optional: if the window
 * looks different in a new version, the button is left out and the rest works.
 */
const SUN =
  "M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5";

const STYLE = `
  .dynamic-lighting-button {
    display: inline-flex; align-items: center; gap: 8px; flex: none;
    height: 40px; margin: 0 4px; padding: 0 14px 0 10px; border: 0;
    border-radius: 20px; cursor: pointer; background: transparent;
    color: var(--primary-text-color); font: inherit; font-size: 14px;
    font-weight: 500; transition: background-color 180ms ease-in-out;
  }
  .dynamic-lighting-button[aria-pressed="true"] {
    background: var(--state-light-active-color, #ffb04d); color: #1c1200;
  }
  .dynamic-lighting-button:focus-visible {
    outline: 2px solid var(--primary-text-color); outline-offset: 2px;
  }
  .dynamic-lighting-button svg {
    width: 22px; height: 22px; fill: none; stroke: currentColor;
    stroke-width: 2; stroke-linecap: round; stroke-linejoin: round;
  }
  .dynamic-lighting-detail {
    margin: -20px 0 24px; text-align: center; font-size: 14px;
    color: var(--secondary-text-color);
  }
`;

const getHass = () => document.querySelector("home-assistant")?.hass;

/** The switches of Dynamic Lighting for a light, or for the lights in a group. */
const findSwitches = (hass, light) =>
  Object.values(hass.states).filter(
    (state) =>
      state.entity_id.startsWith("switch.") &&
      (state.attributes.light === light ||
        state.attributes.groups?.includes(light)) &&
      state.state !== "unavailable" &&
      hass.entities?.[state.entity_id]?.platform === "dynamic_lighting"
  );

const describe = (states) => {
  const { period, until, paused } = states[0].attributes;
  if (paused) return "Automatic adjustment is paused";
  const manual = states.filter((state) => state.state !== "on").length;
  if (!manual) {
    const same = states.every((state) => state.attributes.period === period);
    return period && same ? `Automatic: ${period}` : "Automatic";
  }
  if (manual < states.length) {
    return `${manual} of ${states.length} lights changed by hand`;
  }
  return until ? `Changed by hand, until ${until}` : "Changed by hand";
};

const create = (root) => {
  const style = document.createElement("style");
  style.textContent = STYLE;
  const detail = document.createElement("div");
  detail.className = "dynamic-lighting-detail";
  const separator = document.createElement("div");
  separator.className = "separator";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "dynamic-lighting-button";
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${SUN}"></path></svg>Auto`;
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    const hass = getHass();
    const states = hass ? findSwitches(hass, button.dataset.light) : [];
    // In a group, the first tap makes all lights automatic if one is not
    const manual = states.filter((state) => state.state !== "on");
    const targets = manual.length ? manual : states;
    if (!targets.length) return;
    hass.callService("switch", manual.length ? "turn_on" : "turn_off", {
      entity_id: targets.map((state) => state.entity_id),
    });
  });
  root.append(style);
  return { detail, separator, button };
};

const refresh = (element) => {
  const root = element.shadowRoot;
  const hass = getHass();
  const light = element.stateObj?.entity_id;
  if (!root || !hass || !light) return;
  const states = findSwitches(hass, light);
  const group = root.querySelector("ha-icon-button-group");
  const parts = element.__dynamicLighting;
  if (!states.length || !group) {
    if (parts) [parts.detail, parts.separator, parts.button].forEach((x) => x.remove());
    return;
  }
  const { detail, separator, button } =
    parts ?? (element.__dynamicLighting = create(root));
  if (button.parentNode !== group || group.lastElementChild !== button) {
    group.append(separator, button);
  }
  const header = root.querySelector("ha-more-info-state-header");
  if (header && header.nextElementSibling !== detail) header.after(detail);

  const text = describe(states);
  if (detail.textContent !== text) detail.textContent = text;
  const pressed = String(states.every((state) => state.state === "on"));
  if (button.getAttribute("aria-pressed") !== pressed) {
    button.setAttribute("aria-pressed", pressed);
  }
  button.title = text;
  button.dataset.light = light;
};

const safely = (element) => {
  try {
    refresh(element);
  } catch (err) {
    if (!safely.warned) console.warn("Dynamic Lighting: no Auto button", err);
    safely.warned = true;
  }
};

/** Keep the button up to date for as long as the window is open. The window is
 *  only redrawn when the light changes, but our switch can change by itself. */
const watch = (element) => {
  safely(element);
  element.__dynamicLightingTimer ??= setInterval(() => {
    if (element.isConnected) {
      safely(element);
    } else {
      clearInterval(element.__dynamicLightingTimer);
      element.__dynamicLightingTimer = undefined;
    }
  }, 300);
};

/** Find elements on the page, also inside other elements. */
const findAll = (tag, root = document) =>
  [...root.querySelectorAll("*")].flatMap((element) => [
    ...(element.localName === tag ? [element] : []),
    ...(element.shadowRoot ? findAll(tag, element.shadowRoot) : []),
  ]);

customElements.whenDefined("more-info-light").then(() => {
  const proto = customElements.get("more-info-light").prototype;
  const { updated } = proto;
  proto.updated = function (...args) {
    updated?.apply(this, args);
    watch(this);
  };
  // The first window can already be drawn before we get here
  findAll("more-info-light").forEach(watch);
});
