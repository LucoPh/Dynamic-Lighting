<img src="images/logo.svg" alt="" width="96">

# Dynamic Lighting for Home Assistant

Changes the brightness and color temperature of your lights through the day, in
periods you choose. Needs Home Assistant 2025.8 or newer.

| Follows the schedule | Changed by hand | A group of lights |
|:---:|:---:|:---:|
| ![A lamp with the Auto button on, and the text Automatic: Evening](images/window-automatic.png) | ![The same lamp with the Auto button off, and the text Changed by hand, until 06:00](images/window-by-hand.png) | ![A group with the Auto button off, and the text 1 of 4 lights changed by hand](images/window-group.png) |

Tap a light to see if it follows the schedule. **Auto** hands it back after you changed
it yourself, also for a whole room or group.

## Install

With [HACS](https://hacs.xyz):

1. In HACS, open the menu with the three dots and choose **Custom repositories**.
2. Paste `https://github.com/LucoPh/Dynamic-Lighting`, choose the type
   **Integration** and add it.
3. Search for **Dynamic Lighting** in HACS and download it.
4. Restart Home Assistant.
5. Go to **Settings > Devices & services > Add integration** and choose
   **Dynamic Lighting**.

Without HACS: copy the folder `custom_components/dynamic_lighting` to
`/config/custom_components/dynamic_lighting`, then continue at step 4.

Nothing has to be added to `configuration.yaml`.

## Change it later

Open **Settings > Devices & services > Dynamic Lighting**.

- **Add period** adds a period. The gear next to a period changes the period, or the
  values of individual lights in it. Its menu deletes it.
- Every screen saves on its own and returns to the menu, so you can change several
  things in a row. To leave a screen without saving, turn on **Go back**.
- The gear of the integration itself opens night mode, manual changes and
  matching bulbs.

## How it works

- **Periods.** During a period, its lights move from the start values to the end
  values. Afterwards they keep the end values until their next period starts.
  If periods overlap, the one that started last wins. The same start and end time
  means the lights go to the end values straight away.
- **Individual lights.** Within a period, any light can have its own brightness and
  color temperature. Those values are used as they are, without matching by lumens.
- **Brightness-only lights** can be in the same period as other lights. What a light
  supports is detected automatically: these lights only get the brightness, and only
  show brightness under their own values. Lights that only go on and off are skipped.
- **Lights that are off stay off.** They get the right setting when switched on.
- **Preparing lights that are off** is for lights in Zigbee2MQTT, all or some. They
  also get their setting while they are off, so that they do not come on at their old
  brightness first. It sets `execute_if_off` on the light and then sends changes with
  `"state": null`. Not every light supports this.
- **Night mode** is one fixed setting for all lights between two times: every
  night, or only after you press a button. The button is ignored outside those
  times, and night mode ends by itself at the end time.
- **Manual changes.** A light you change while it is on is left alone until the
  time you set, until you press *Reset manual changes*, or until night mode is
  started with the button.
- **Matching bulbs.** Fill in the lumens of your lights and the brighter ones are
  dimmed to match the lowest number.

## Entities

| Entity | Use |
|---|---|
| `switch.dynamic_lighting_automatic_adjustment` | Pause and resume everything |
| `switch.dynamic_lighting_night_mode` | Start or end night mode (only with "after I press a button") |
| `switch.dynamic_lighting_<light>_automatic` | One for each light. Off means you changed it by hand. Turn it on to reset that light, or off to leave it alone |
| `button.dynamic_lighting_reset_manual_changes` | Hand all manual lights back |
| `sensor.dynamic_lighting_current_period` | Active period, with the setting of each light |
| `sensor.dynamic_lighting_manual_lights` | Lights you changed by hand |

The window that opens when you tap a light also gets an **Auto** button. It does the
same as the switch of that light. For a room or group it works on all lights in it
that are in one of your periods. After an update, refresh the page to see it.

The action `dynamic_lighting.reset_manual` resets the lights you give it, or all of
them if you give none:

```yaml
action: dynamic_lighting.reset_manual
data:
  lights:
    - light.kitchen
    - light.hallway
```

## Coming from Daylight Lighting

Before version 2, this integration was called Daylight Lighting. To switch:

1. Restart Home Assistant, so that HACS looks for the new folder.
2. In HACS, choose **Update information**, update, and restart again.
3. Add the integration **Dynamic Lighting** and choose **Take over my settings**.
   This removes the old one from Home Assistant.
   If the name is in the list twice, one of them is the old one. It says that only
   one configuration is allowed. Choose the other.
4. Its entities now start with `dynamic_lighting`. Change them in your automations
   and dashboards.
5. Delete the old folder `/config/custom_components/daylight_lighting`.

## Remove

Delete the integration in **Settings > Devices & services**, remove it in HACS (or
delete the folder) and restart Home Assistant.

## Development

```
pip install -r requirements_test.txt
pytest
```
