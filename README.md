# sqm-le-tcp2mqtt-py
Python bridge from a Unihedron SQM-LE ( Sky Quality Meter, Ethernet version ) to MQTT, with Home
Assistant discovery. The sibling of
[skyalert-http2mqtt-py](https://github.com/AstronomyAcres/skyalert-http2mqtt-py): same layout,
common options and payloads.

## Installation:
```
git clone https://github.com/AstronomyAcres/sqm-le-tcp2mqtt-py.git
cd sqm-le-tcp2mqtt-py
make install
```
Find the address of the SQM-LE. On a computer with several networks, add the broadcast address of
the right one, e.g. `--discover 192.168.1.255`:
```
sqm-le-tcp2mqtt.py --discover
```
Set the address ( `-a` ) and the other options in `/etc/default/sqm-le`, then:
```
systemctl daemon-reload
systemctl enable --now sqm-le
journalctl -u sqm-le -f
```
Without `-b` the readings are printed instead of published, to try it out:
`python3 sqm-le-tcp2mqtt.py -a 192.168.1.50`

Give the SQM-LE a fixed address, e.g. a DHCP reservation for the MAC address `--discover` shows.

## Topics:
Each reading is a JSON message on `<topic>/<key>`, and all of them together on `<topic>/status`:
```
sqm-le/mpsas {"name": "Sky Brightness", "value": 21.87, "unit": "mag/arcsec2", "saturated": false, "epoch": 1798595093}
```

| Key                            | Reading                                                             |
|--------------------------------|---------------------------------------------------------------------|
| `mpsas`                        | Sky brightness, mag/arcsec2 ( high is dark ). `saturated`: true at 0.00, too bright for the unit |
| `mpsas_raw`                    | The same without the unit's averaging                               |
| `nelm`                         | Naked eye limiting magnitude, an approximation                      |
| `luminance`                    | cd/m2                                                               |
| `nsu`                          | Natural sky units: 1 is a natural clear sky ( 21.6 mag/arcsec2 ), higher is brighter |
| `temperature`, `temperature_f` | Temperature at the light sensor, degC and degF                      |
| `frequency`                    | Light sensor frequency, Hz ( 0 under a dark sky, see `period` )     |
| `period`                       | Light sensor period, s, and in `counts` of 1 / 460800 s             |
| `freshness`                    | `frequency` or `period`: a new reading, measured that way; `stale`: no new one since the last request |
| `version`                      | Firmware, protocol, model and serial number, always retained        |
| `calibration`                  | Calibration of the unit, always retained                            |
| `availability`                 | `online` / `offline`, always retained                               |

- `nelm`, `luminance` and `nsu` are computed from `mpsas` with the formulas of the manual,
  section 2.1.3.
- `mpsas_raw` and `freshness` need firmware 58 or later.
- In the dark the unit averages its last 8 readings, and each takes seconds: `mpsas` follows a
  change slowly. `stale` is normal then.
- `availability` turns `offline` when the SQM-LE could not be read for 3 updates, when the bridge
  stops, and when its connection to the broker is lost. With `-r` the last readings stay on the
  broker, so check `epoch` ( or `availability` ).
- The unit serves one connection at a time and refuses others. The bridge disconnects after each
  reading, so other programs can use the unit in between, and tries a failed reading 5 times. A program
  that stays connected still blocks it: better let that one read the values from MQTT.
- Only requests are sent to the unit ( `ix`, `cx`, `r1x` or `rx` ), never a setting.

## Home Assistant:
With `--ha-discovery`, the readings are announced as one device, under
`<--ha-prefix>/sensor/<node>/`, where the node is the topic with `/` replaced by `_`. Entities
become unavailable without a reading for 5 updates ( at least 2 minutes ).

## Syntax Help:
```
usage: sqm-le-tcp2mqtt.py [-h] (-a HOST[:PORT] | --discover [BROADCAST]) [-b BROKER] [-i INTERVAL]
                          [-r] [-t TOPIC] [--ha-discovery] [--ha-prefix HA_PREFIX]
                          [--ha-name HA_NAME]

options:
  -h, --help            show this help message and exit
  -a, --address HOST[:PORT]
                        Address of the SQM-LE ( default port: 10001 )
  --discover [BROADCAST]
                        List the units on the network and exit. With several networks, give the
                        broadcast address of the unit's, e.g. 192.168.1.255
  -b, --broker BROKER   MQTT Broker to publish to ( none: print to stdout )
  -i, --interval INTERVAL
                        MQTT update interval ( default 15 second )
  -r, --retain          MQTT Retain?
  -t, --topic TOPIC     MQTT topic prefix ( default: sqm-le )

Home Assistant:
  MQTT discovery. Off unless --ha-discovery is given.

  --ha-discovery        Publish Home Assistant discovery configs
  --ha-prefix HA_PREFIX
                        Discovery prefix ( default: homeassistant )
  --ha-name HA_NAME     Device name in Home Assistant ( default: SQM-LE, plus the last part of the
                        topic, e.g. 'SQM-LE dome' )
```

## Tests:
The tests use a simulated SQM-LE, so no hardware is needed: `make test`

## License:
Copyright (C) 2026 Michael J. Kidd

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU Affero General Public License, version 3, as published by
the Free Software Foundation. It is distributed WITHOUT ANY WARRANTY; see the
[LICENSE](LICENSE) file for details.
