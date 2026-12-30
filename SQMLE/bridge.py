# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

'''
Unihedron SQM-LE ( Ethernet version ) Python -to- MQTT Bridge
by Michael J. Kidd
https://github.com/linuxkidd/

- Provides decoded data to MQTT in JSON format.
- Home Assistant MQTT discovery ( --ha-discovery ).

For command line option help, please run with --help.
'''
import argparse
import json
import math
import signal
import sys
import threading
import time
from dataclasses import asdict
from typing import Optional
import SQMLE as sqm
from SQMLE import hass

# Cycles without any reply before the availability turns "offline"
MAX_FAILURES = 3


def signal_handler(signum, frame): # pylint: disable=unused-argument
    """Exit cleanly on SIGINT / SIGTERM"""
    print(f'{signal.Signals(signum).name} received.  Terminating.', flush=True)
    sys.exit(0)


def decode(reading: sqm.Reading) -> dict:
    """The published readings"""
    out = {}

    def add(key, name, value, unit=None, **extra):
        if value is None:       # not delivered by this firmware
            return
        out[key] = { 'name': name, 'value': value }
        if unit:
            out[key]['unit'] = unit
        out[key].update(extra)

    mpsas = reading.mpsas
    # 0.00: the light has reached the upper brightness limit of the unit
    add('mpsas', 'Sky Brightness', mpsas, 'mag/arcsec2', saturated=mpsas == 0)
    add('mpsas_raw', 'Sky Brightness, not averaged', reading.mpsas_raw, 'mag/arcsec2')
    add('nelm', 'Naked Eye Limiting Magnitude', round(sqm.nelm(mpsas), 2), 'mag')
    # these span many decades: keep significant digits, not decimals
    add('luminance', 'Luminance', float(f"{sqm.luminance(mpsas):.4g}"), 'cd/m2')
    add('nsu', 'Natural Sky Units', float(f"{sqm.natural_sky_units(mpsas):.4g}"), 'NSU')
    add('temperature', 'Sensor Temperature', reading.temperature, 'degC')
    add('temperature_f', 'Sensor Temperature', round(reading.temperature * 1.8 + 32, 1), 'degF')
    add('frequency', 'Sensor Frequency', reading.frequency, 'Hz')
    add('period', 'Sensor Period', reading.period, 's', counts=reading.counts)
    add('freshness', 'Reading Freshness', reading.freshness)
    return out


class Bridge: # pylint: disable=too-many-instance-attributes
    """Polls an SQM-LE and publishes the readings"""

    def __init__(self, device, publish, interval: float = 15,
                 discovery: Optional[hass.Discovery] = None):
        self.device = device
        self.publish = publish
        self.interval = interval
        self.discovery = discovery
        self.failures = 0
        self.info = None
        self.calibration = None

    def cycle(self) -> dict:
        """One full read / decode / publish cycle; returns the status dict"""
        try:
            reading = self.device.read()
        except sqm.SQMException as exc:
            print(f"Could not read the SQM-LE: {exc}", flush=True)
            self.failures += 1
            if self.failures == MAX_FAILURES:
                self.publish.set_available(False)
            return {}
        self.failures = 0
        self.publish.set_available(True)
        self.publish_unit()
        out = decode(reading)
        epoch = math.floor(time.time())
        for entry in out.values():
            entry['epoch'] = epoch
        if self.discovery:
            self.discovery.update(list(out), self.info)
        for key, entry in out.items():
            self.publish(key, entry)
        self.publish('status', out)
        return out

    def publish_unit(self):
        """The unit information and calibration, when they changed"""
        if self.device.info != self.info:
            self.info = self.device.info
            self.publish('version', { 'name': 'FW Version', 'value': self.info.feature,
                                      **asdict(self.info) }, True)
        if self.device.calibration != self.calibration:
            self.calibration = self.device.calibration
            self.publish('calibration', { 'name': 'Calibration',
                                          **asdict(self.calibration) }, True)

    def run(self):
        """Poll forever"""
        while True:
            started = time.monotonic()
            self.cycle()
            time.sleep(max(self.interval - ( time.monotonic() - started ), 0))


class MqttPublisher: # pylint: disable=too-many-instance-attributes
    """
    Publishes to an MQTT broker, connecting in the background ( paho reconnects
    by itself ). Retained messages are sent again on every (re)connect.
    <topic>/availability is "online" while the SQM-LE replies, else "offline",
    also after close() or, through the last will, a lost connection.
    """

    def __init__(self, broker: str, topic: str, retain: bool, port: int = 1883):
        import paho.mqtt.client as mqtt # pylint: disable=import-outside-toplevel
        self.mqtt = mqtt
        self.broker = broker
        self.topic = topic.rstrip("/")
        self.retain = retain
        self.availability = f"{self.topic}/availability"
        self.retained = { self.availability: "offline" }
        self.lock = threading.Lock()
        self.connected = threading.Event()

        # An empty client id lets the broker tell several instances apart
        if hasattr(mqtt, "CallbackAPIVersion"):
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        else:   # paho-mqtt 1.x
            self.client = mqtt.Client()
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.will_set(self.availability, "offline", retain=True)
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)
        self.client.connect_async(broker, port=port)
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason_code, *args): # pylint: disable=unused-argument
        """Connected: send the retained messages again, the availability included"""
        print(f"MQTT connected to {self.broker}: {reason_code}", flush=True)
        if getattr(reason_code, "is_failure", reason_code != 0):
            return
        with self.lock:
            self.connected.set()
            for topic, text in self.retained.items():
                client.publish(topic, text, retain=True)

    def on_disconnect(self, client, userdata, *args): # pylint: disable=unused-argument
        """Disconnected: paho reconnects by itself"""
        self.connected.clear()
        print(f"MQTT disconnected from {self.broker}: {args}", flush=True)

    def wait_connected(self, timeout: float) -> bool:
        """Wait up to timeout seconds for the first connection"""
        return self.connected.wait(timeout)

    def set_available(self, available: bool):
        """Publish whether the SQM-LE replies, when that changed"""
        text = "online" if available else "offline"
        if self.retained[self.availability] != text:
            print(f"SQM-LE {text}", flush=True)
            self.publish_topic(self.availability, text, True)

    def __call__(self, key, payload, retain_override=None):
        """Publish a reading to <topic>/<key>"""
        keep = self.retain if retain_override is None else retain_override
        self.publish_topic(f"{self.topic}/{key}", payload, keep)

    def publish_topic(self, topic: str, payload, retain: bool):
        """Publish to any topic; a dict payload is sent as JSON"""
        text = payload if isinstance(payload, str) else json.dumps(payload)
        with self.lock:
            if retain:
                self.retained[topic] = text
            if not self.connected.is_set():
                return      # retained messages go out on connect
            info = self.client.publish(topic, text, retain=retain)
        if info.rc != self.mqtt.MQTT_ERR_SUCCESS:
            print(f"MQTT publish to '{topic}' failed: {self.mqtt.error_string(info.rc)}",
                  flush=True)

    def close(self):
        """Announce offline and disconnect"""
        if self.connected.is_set():
            info = self.client.publish(self.availability, "offline", retain=True)
            try:
                info.wait_for_publish(timeout=2)
            except (RuntimeError, ValueError):
                pass
        self.client.disconnect()
        self.client.loop_stop()


class StdoutPublisher:
    """Print what would be published, when no broker is given"""

    def __init__(self, topic: str):
        self.topic = topic.rstrip("/")
        self.available = False

    def set_available(self, available: bool):
        """Print a change of the availability"""
        if available != self.available:
            self.available = available
            self.publish_topic(f"{self.topic}/availability",
                               "online" if available else "offline", True)

    def __call__(self, key, payload, retain_override=None): # pylint: disable=unused-argument
        """Print a reading"""
        self.publish_topic(f"{self.topic}/{key}", payload, False)

    def publish_topic(self, topic: str, payload, retain: bool): # pylint: disable=unused-argument
        """Print a message"""
        text = payload if isinstance(payload, str) else json.dumps(payload)
        print(f"{topic} {text}", flush=True)

    def close(self):
        """Nothing to close"""


def address(text: str) -> tuple:
    """HOST or HOST:PORT, as ( host, port )"""
    host, _, port = text.partition(":")
    if not host or ( port and not ( port.isdigit() and 0 < int(port) < 65536 ) ):
        raise argparse.ArgumentTypeError(f"not HOST or HOST:PORT: {text!r}")
    return host, int(port or sqm.PORT)


def build_parser() -> argparse.ArgumentParser:
    """The command line options"""
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("-a", "--address", type=address, metavar="HOST[:PORT]",
                        help=f"Address of the SQM-LE ( default port: {sqm.PORT} )")
    source.add_argument("--discover", nargs="?", const="255.255.255.255", metavar="BROADCAST",
                        help="List the units on the network and exit. With several networks, "
                             "give the broadcast address of the unit's, e.g. 192.168.1.255")
    parser.add_argument("-b", "--broker", default="",
                        help="MQTT Broker to publish to ( none: print to stdout )")
    parser.add_argument("-i", "--interval", default=15, type=float,
                        help="MQTT update interval ( default %(default)s second )")
    parser.add_argument("-r", "--retain", action='store_true', help="MQTT Retain?")
    parser.add_argument("-t", "--topic", default="sqm-le",
                        help="MQTT topic prefix ( default: %(default)s )")
    ha_group = parser.add_argument_group(
        "Home Assistant", "MQTT discovery. Off unless --ha-discovery is given.")
    ha_group.add_argument("--ha-discovery", action="store_true",
                          help="Publish Home Assistant discovery configs")
    ha_group.add_argument("--ha-prefix", default="homeassistant",
                          help="Discovery prefix ( default: %(default)s )")
    ha_group.add_argument("--ha-name",
                          help="Device name in Home Assistant ( default: SQM-LE, plus the "
                               "last part of the topic, e.g. 'SQM-LE dome' )")
    return parser


def list_units(broadcast: str) -> int:
    """Print the units found; returns the exit status"""
    found = sqm.discover(broadcast)
    for host, mac in sorted(found.items()):
        try:
            unit = sqm.SQMLE(host)
            unit.read()
            text = f"SQM-LE serial {unit.info.serial}, firmware {unit.info.feature}"
        except sqm.SQMException as exc:
            text = f"no SQM-LE data ( {exc} )"
        print(f"{host}  {mac}  {text}", flush=True)
    if not found:
        print(f"No reply to a broadcast to {broadcast}", file=sys.stderr)
    return 0 if found else 1


def main(argv=None):
    """Command line entry point"""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.interval < math.inf:
        parser.error("--interval must be at least 1")

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    if args.discover:
        sys.exit(list_units(args.discover))

    if args.broker:
        publish = MqttPublisher(args.broker, args.topic, args.retain)
    else:
        publish = StdoutPublisher(args.topic)
    try:
        if args.broker and not publish.wait_connected(10):
            print(f"MQTT broker {args.broker} not reachable yet: retrying in the background",
                  flush=True)
        discovery = None
        if args.ha_discovery:
            discovery = hass.Discovery(publish.publish_topic, args.topic, prefix=args.ha_prefix,
                                       name=args.ha_name,
                                       expire_after=int(max(5 * args.interval, 120)))
        host, port = args.address
        print(f"Reading {host}:{port} every {args.interval:g} seconds", flush=True)
        Bridge(sqm.SQMLE(host, port), publish, args.interval, discovery).run()
    finally:
        publish.close()
