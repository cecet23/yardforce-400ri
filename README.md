# Yard Force 400Ri for Home Assistant

<img src="custom_components/yardforce_400ri/brand/icon.png" width="96" alt="">

Unofficial Home Assistant integration for the **Yard Force 400Ri** robotic lawn mower, the one controlled by the **CloudHawk** app.

> [!WARNING]
> **Tested on one mower only: a Yard Force 400Ri with firmware `RM V5.02_2020`.**
> Other models that use the CloudHawk app may or may not work.
> This integration starts a machine with blades. 

## What you get

| Entity | What it does |
|---|---|
| Lawn mower | Start, Pause, Return to dock |
| Allow start (switch) | Safety switch: Start only works while it is on. It turns itself off after each start and at every restart |
| Mowing time (number) | How long a start lasts, from 1 to 10 hours |
| State | Cutting, charging, returning home, stuck, lifted, outside boundary... |
| Battery, Charging, Battery voltage | Battery level and status |
| Mowing window | On while the time window written by Home Assistant is stored in the mower |
| Last mow start, Last mow end | Read from the mower's own log. The end is empty while it is still mowing |
| Last error, Last error time | The last error stored in the mower, for example no signal, stuck or lifted |
| Edge cut at start (switch) | Whether the mower cuts along the wire every time it starts |
| Mower rain sensor (switch) | Turns the mower's own rain sensor on or off |
| Work hours, Firmware | Diagnostics |

The log, the last error and the two settings are read when Home Assistant connects, every time the mower docks, and once an hour. If your mower does not support them, they stay unknown or unavailable and everything else works.

The interface is in English and Italian.

## How it works

### The temporary schedule

On the tested firmware the mower refuses to leave the dock outside its own schedule: with the app's Play button it stays in "spare time" or turns back after a few seconds. There is no "mow now" command that works. So the integration uses a small trick: **it writes a fake schedule that covers only the time you need, and removes it afterwards.**

When you press **Start** (with **Allow start** on), Home Assistant:

1. sets the date and time in the mower;
2. writes a schedule with one window, for today only, from now until the end of **Mowing time**. For example, a start at 14:00 with 4.5 hours becomes 13:59 - 18:30. The extra minute is there because the mower's clock has no seconds;
3. reads the schedule back, and stops here if the mower did not store it correctly;
4. sends the Start command.

The window is removed, and the schedule left empty, when:

- the time is up: the mower is also sent back to the dock;
- you press **Dock** or **Pause**, from a button or from an automation;
- the start fails: the mower is also sent back, in case it had left anyway.

Good to know:

- The mower's schedule is **weekly**. If the window were left there, the mower would go out again at the same time next week. That is why Home Assistant always clears it, remembers it across restarts, keeps retrying if the mower cannot be reached, and shows a warning under **Settings > Repairs** until it succeeds.
- **Any schedule you set in the app is replaced** at the first start, and is not put back.
- **Use Start in Home Assistant, not Play in the app.** Without a window in the mower, Play makes it leave the dock and turn back after a few seconds.
- While going back to the dock, the mower confirms a start but ignores it. If you press Start then, Home Assistant stops it first, unless the battery is below 30%.
- The app may show the temporary schedule while the mower is working. It may also keep showing an old one for a while: close it and open it again.
- **Mowing window** tells you whether the fake schedule is in the mower right now. Its `until` attribute is the end time.
- The window includes the time spent charging, so 4.5 hours of window is not 4.5 hours of cutting.

### Scheduling, rain and wet grass

The integration itself only starts and stops the mower. **It does not decide when to mow and knows nothing about the weather.** That part is a set of ready-made rules, [`examples/mower_rules.yaml`](examples/mower_rules.yaml), which you can adapt and change from Home Assistant without touching the code. They do not use or change the mower's own rain sensor: that is the **Mower rain sensor** switch, which you control. If you leave it on, the mower can also react to rain by itself.

**When it starts.** On the days you choose, between **Start from** and **Start until**, Home Assistant checks every 5 minutes. As soon as the grass is considered dry, it starts the mower, once a day at most.

**When the grass is considered dry.** All of these must be true, for the sensors you have:

| Check | Default |
|---|---|
| It is not raining | |
| Enough time since light rain (under 2 mm) | 6 hours |
| Enough time since heavy rain (2 mm or more) | 24 hours |
| Irrigation is off, and enough time has passed since it ran | 6 hours |
| Air humidity is not too high | 75% at most |
| The temperature is far enough from the dew point, so there is no dew | 4 °C at least |
| Soil moisture is not too high (optional) | 100, meaning not used |
| The mower is connected and docked | |

Showers less than 6 hours apart count as the same rain, and their millimetres add up. `sensor.mower_verdict` always shows the result and the reason, for example `No: it rained 5.5 mm, 18 h to wait`.

**If it rains while mowing.** The mower is called back and the window is removed, even if it was charging at that moment. It does not go out again that day.

**If the grass never dries in time.** You get a notification with the reason. With **Catch up the next day** on, it tries again every following day until it manages to mow.

**In the evening.** At **Home by** the mower is called back, even if the mowing time is not over.

**If something is wrong.** You get a notification when the mower is stuck, lifted, tilted, turned over or outside the boundary, when it does not get back to the dock within 30 minutes, or when it stops answering for 15 minutes while it should be mowing.

`sensor.mower_today` sums up the day: `Scheduled`, `Catch-up`, `Done` or `Rest`.

## Before you install

- Choose how to connect:

  | | Local ([2a](#2a-connect-locally-without-the-cloud)) | Cloud ([2b](#2b-connect-through-the-cloud)) |
  |---|---|---|
  | Works without internet | Yes | No |
  | Router able to redirect one device's connections | **Needed** | Not needed |
  | Mower ID and access code to find | No, Home Assistant finds the mower | **Yes**, once, with a computer and your phone |
  | CloudHawk app | Works, unless you turn it off | Works |

  With the cloud, if the manufacturer's server changes or closes, the integration stops working.
- **Starting the mower from Home Assistant overwrites the schedule set in the app**, as explained above. Leave the schedule in the app empty.

## 1. Install

Requires Home Assistant 2026.3 or later.

**Marketplace** (Home Assistant 2026.11 or later): open **Settings > Marketplace**, choose **Add from link** and paste `https://github.com/cecet23/yardforce-400ri`. Install it and restart Home Assistant.

**HACS** (earlier versions): open the three-dot menu, choose **Custom repositories**, paste the same address and select the type **Integration**. Install it and restart Home Assistant.

**Manual**: copy the folder `custom_components/yardforce_400ri` into `config/custom_components/` and restart Home Assistant.

## 2a. Connect locally, without the cloud

The best choice if your router can redirect the connections of a single device. No codes to find. If it cannot, go to [2b](#2b-connect-through-the-cloud).

> [!NOTE]
> Tested on the same single 400Ri, with a MikroTik router. It worked for reading data, starting, pausing and docking, and the mower came back by itself after Home Assistant was unavailable for a minute.

**How it works.** At power-on the mower contacts a fixed address, `3.71.207.167` port `33471`, which tells it where its server is. Your router sends that request to Home Assistant, which answers "your server is me". From then on the mower talks directly to Home Assistant. It uses an IP address, not a name, so DNS tools such as Pi-hole or AdGuard cannot do this.

You need a router that can redirect the connections of a single device, such as MikroTik, OpenWrt, pfSense or OPNsense, and you should know how to undo the change. No codes are needed.

1. Give the mower and Home Assistant fixed addresses on your network.
2. On the router, redirect the mower's connections for `3.71.207.167:33471` to Home Assistant, same port. On a MikroTik, with the mower at `192.0.2.10` and Home Assistant at `192.0.2.20` (use your own addresses):

   ```
   /ip firewall nat add chain=dstnat action=dst-nat protocol=tcp src-address=192.0.2.10 dst-address=3.71.207.167 dst-port=33471 to-addresses=192.0.2.20 comment="mower local"
   /ip firewall nat add chain=srcnat action=masquerade protocol=tcp src-address=192.0.2.10 dst-address=192.0.2.20 dst-port=33471 comment="mower local"
   ```

   The second rule is needed when both devices are on the same network.
3. In Home Assistant, go to **Settings > Devices & services > Add integration**, search for **Yard Force 400Ri** and choose **Local**.
4. When asked, turn the mower off and on again. Home Assistant shows the ID of the mower it found: check that it is yours and confirm.

Already using the cloud? Do steps 1 and 2, choose **Local** in the integration's options, then turn the mower off and on again.

**Keep the CloudHawk app working** is on by default: Home Assistant passes messages to the cloud and back. If the cloud is not reachable, Home Assistant keeps working without it. Turn it off to cut the cloud completely; the app then stops working.

Good to know:

- Home Assistant listens on TCP ports 33471 and 33475. Only one mower at a time can use the local connection.
- If Home Assistant is off, the app cannot reach the mower either.
- Nothing on this side is protected by a password or encryption: anyone on your local network could pretend to be the mower or the server. Do not open these ports to the internet.
- **To go back**, disable the two router rules and turn the mower off and on again. If you set it up through the cloud, choose **Manufacturer's cloud** in the options; otherwise remove the integration and add it again through the cloud.

## 2b. Connect through the cloud

**You only need this if your router cannot redirect connections, or you prefer not to change it.** If you connected locally, skip to [Start the mower](#3-start-the-mower).

### Get the mower ID and the access code

The CloudHawk app sends both to the server every time it connects. You route your phone through your computer for a minute, and a small script picks them out. Only do this with your own mower and your own account.

You need a computer and a phone on the same Wi-Fi network, with the CloudHawk app already working on the phone.

1. On the computer, install [mitmproxy](https://mitmproxy.org) and download [`tools/find_codes.py`](tools/find_codes.py).
2. On the phone, install the **WireGuard** app. Then **force-close CloudHawk**.
3. On the computer, open a terminal in the folder that contains the script and run:

   ```
   mitmweb --mode wireguard --allow-hosts ":33473$" -s find_codes.py
   ```

   If the firewall asks, allow access on private networks. The phone connects on UDP port 51820.
4. A web page opens. In its **Capture** tab there is a QR code under *WireGuard Server*. In the WireGuard app, add a tunnel by scanning it, then turn the tunnel on.
5. Open CloudHawk and wait until it shows your mower.
6. The terminal now shows something like this (these values are made up):

   ```
   Server: 192.0.2.1   Port: 33473
   Access code (SECRET): 55aa2401031041414141...
   Mower ID: 0a1b2c3d4e5f
   ```

7. Copy the values. Then turn the tunnel off, delete it from the phone and close mitmweb.

You do **not** need to install the mitmproxy certificate on the phone. With `--allow-hosts`, everything except the mower connection passes through without being read.

> [!CAUTION]
> The access code is like a password: with the mower ID, it lets anyone control your mower. Never post it in an issue, a forum or a screenshot.

**Nothing shows up?**

- Check that the phone still has internet while the tunnel is on. If it does not, the computer's firewall is probably blocking UDP port 51820.
- Force-close CloudHawk and open it again. The access code is sent only when the app connects.
- Your app may use a different port. Run the command again without `--allow-hosts ":33473$"`. Other apps may complain about certificates while the tunnel is on; that is expected.

The mower ID is normally the Wi-Fi MAC address of the mower, so you may also find it in your router. A Wi-Fi extender can change its first half: in that case trust the script. The access code can only be found with the script.

**More than one mower?** The script may print several IDs. Open one mower at a time in the app to tell them apart.

### Set it up

1. Go to **Settings > Devices & services > Add integration** and search for **Yard Force 400Ri**.
2. Choose the cloud, then enter the mower ID and the access code.
3. Leave server and port as they are, unless the script printed different ones.

## 3. Start the mower

1. Set **Mowing time**.
2. Turn on **Allow start**.
3. Press **Start** on the lawn mower.

In an automation:

```yaml
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.yard_force_400ri_allow_start
  - action: lawn_mower.start_mowing
    target:
      entity_id: lawn_mower.yard_force_400ri
```

A start never goes past midnight: the window ends at 23:59 at the latest.

## 4. Add the scheduling and rain rules (optional)

This part decides by itself when to mow. **No sensor is required**: with none at all, the rules still handle days, times, the evening return and the alerts. Each sensor you add turns on one more check, and the checks without a sensor are skipped.

### Which sensors you can use

| Name in the file | What to look for | Unit | What it adds |
|---|---|---|---|
| `sensor.my_rain_rate` | Rain rate, rain intensity | mm/h | Does not start in the rain, and comes back if it starts raining |
| `sensor.my_total_rain` | Total rain, or yearly rain | mm | Knows how much it rained, to choose between the short and the long wait |
| `sensor.my_humidity` | **Outdoor** humidity | % | Waits when the air is too humid |
| `sensor.my_temperature` and `sensor.my_dew_point` | **Outdoor** temperature and dew point, both needed | °C | Waits when there may be dew |
| `switch.my_irrigation_1`, `_2` | The switches of the irrigation zones where the mower works | | Waits after irrigation |
| `sensor.my_soil_moisture_1`, `_2` | Soil moisture in the same zones | % | Waits when the soil is wet. Also needs **Mower maximum soil moisture** below 100 |
| `notify.my_phone` | `notify.mobile_app_` followed by the name of your phone | | Sends the alerts |

To find your names, open **Developer tools > States** and search for "rain", "humidity" or "dew". For example, an Ecowitt gateway has sensors called *Rain rate*, *Total rain*, *Humidity*, *Outdoor temperature* and *Dewpoint*.

- **Total rain** must be a counter that goes up while it rains. It may restart from zero every day or every year. Do not use "rain in the last hour" or similar, which goes down by itself.
- **Rain rate without total rain** works too: the amount is unknown, so the rules always use the long wait.
- **No dew point?** Create one with a template sensor from your outdoor temperature and humidity. You can copy the formula from [`examples/mower_weather.yaml`](examples/mower_weather.yaml).
- **No weather station?** Copy [`examples/mower_weather.yaml`](examples/mower_weather.yaml) too: it fills in rain, humidity, temperature and dew point from a Home Assistant weather entity. These are values for your area, not for your lawn, so a local shower can be missed.
- **A sensor that stops working** is not skipped: the mower does not start until it comes back, and the verdict tells you which one it is.

### Set up the rules

1. In `configuration.yaml`, turn on packages if you have not done it yet:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

2. Copy [`examples/mower_rules.yaml`](examples/mower_rules.yaml) into `config/packages/`.
3. With find and replace, put your names in place of the ones in the table above. Leave the names of what you do not have as they are. If your mower's entities are not called `yard_force_400ri`, replace those too.
4. Check the configuration under **Developer tools**, then restart Home Assistant.
5. In **Developer tools > States**, open `sensor.mower_verdict` and read `skipped_checks`. If it lists a sensor that you do have, its name is misspelled in the file.
6. Run the script **Mower - set default values** once. It sets the values listed in [How it works](#scheduling-rain-and-wet-grass), Monday, Wednesday and Friday, start between 14:00 and 16:30, home by 20:30.
7. Change what you want: days, times and limits are ordinary entities you can put on a dashboard.
8. When you are ready, turn on **Mower automatic mowing**. It is off by default.

Rain that fell before the first run is not known: do not turn on automatic mowing right after a storm.

> [!NOTE]
> Automatic starts have worked on a real mower, but only on a few days in December. Coming back when it rains and catch-up days have been tested only with a simulated mower and simulated weather. The defaults are a cautious starting point: adjust them to your lawn.

> [!TIP]
> Before you trust a humidity sensor, look at its history for a few days. One that jumps up and down can start the mower on wet grass. If you have two, use the steadier one.

## Known limits

- **Drizzle can go unnoticed.** Rain gauges often read 0 mm in a light drizzle, so the rules do not see it.
- Turning the mower's rain sensor and the edge cut on and off has been tested on the real mower: the settings are stored and read back. How well the sensor itself notices rain is another matter.
- It has not been checked whether the mower goes back out by itself after recharging within the same window.
- The connection to the manufacturer's server is not encrypted. That is how the app and the mower work, and this integration cannot change it.
- Do not remove the integration while the mower is working: the window would stay in the mower, which could start again the following week.

## If something goes wrong

| Message | What to do |
|---|---|
| The server refused the access code | Get the code again with the steps above |
| The server does not answer | Check the internet connection, and compare server and port with those printed by the script |
| Entities unavailable with the local connection | Check the router rules, then turn the mower off and on again |
| Entities unavailable | The mower has not sent anything for about 11 minutes: check that it is on and has Wi-Fi |

When you open an issue, give the model, the firmware and what happened. Debug logs leave out the mower ID and the access code, but read them before posting.

**Tried it on another model?** Please open an issue, whether it works or not.

## Uninstall

Make sure the mower is docked and **Mowing window** is off. Remove the integration from **Devices & services**, delete `packages/mower_rules.yaml` if you added it, delete `custom_components/yardforce_400ri` (or uninstall it from the Marketplace or HACS) and restart Home Assistant.

## Credits

State and command codes come from [cloudhawk-mower](https://github.com/nathanmarlor/cloudhawk-mower) by nathanmarlor (MIT). If your CloudHawk mower has Bluetooth, look at that project too: it works locally, without the cloud.

Released under the [MIT License](LICENSE). Not affiliated with or endorsed by Yard Force or CloudHawk. All trademarks belong to their owners.
