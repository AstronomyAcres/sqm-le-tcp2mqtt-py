# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

'''
Home Assistant MQTT discovery for sqm-le-tcp2mqtt

Publishes a retained discovery config for each reading the SQM-LE delivered.
See https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery
'''
import re
from typing import Callable, Dict, Optional

from SQMLE import FRESHNESS, UnitInfo, __version__

REPO = "https://github.com/AstronomyAcres/sqm-le-tcp2mqtt-py"


def _sensor(name, unit, icon, precision, **extra) -> dict:
    """Discovery fields of a numeric sensor"""
    cfg = { 'name': name, 'unit_of_measurement': unit, 'icon': icon,
            'suggested_display_precision': precision, 'state_class': 'measurement', **extra }
    return { k: v for k, v in cfg.items() if v is not None }


# Published key -> discovery fields
ENTITIES = {
    'mpsas':       _sensor("Sky brightness", "mag/arcsec²", "mdi:weather-night", 2),
    'mpsas_raw':   _sensor("Sky brightness (not averaged)", "mag/arcsec²", "mdi:weather-night", 2,
                           entity_category="diagnostic"),
    'nelm':        _sensor("Naked eye limiting magnitude", "mag", "mdi:eye", 2),
    'luminance':   _sensor("Luminance", "cd/m²", "mdi:brightness-6", 6),
    'nsu':         _sensor("Natural sky units", "NSU", "mdi:star-four-points", 2),
    'temperature': _sensor("Sensor temperature", "°C", "mdi:thermometer", 1,
                           device_class="temperature"),
    'frequency':   _sensor("Sensor frequency", "Hz", "mdi:sine-wave", 0,
                           device_class="frequency", entity_category="diagnostic"),
    'period':      _sensor("Sensor period", "s", "mdi:timer-outline", 3,
                           device_class="duration", entity_category="diagnostic"),
    'freshness':   { 'name': "Reading freshness", 'icon': "mdi:update", 'device_class': "enum",
                     'options': list(FRESHNESS.values()), 'entity_category': "diagnostic" },
}


def node_id(topic: str) -> str:
    """A discovery node id from the MQTT topic prefix, e.g. sqm-le_dome"""
    return re.sub(r"[^A-Za-z0-9_-]", "_", topic).strip("_") or "sqm-le"


def default_name(topic: str) -> str:
    """Device name: "SQM-LE", or "SQM-LE dome" for sqm-le/dome"""
    last = topic.rstrip("/").split("/")[-1]
    return "SQM-LE" if last.lower() in ("", "sqm-le") else f"SQM-LE {last}"


class Discovery: # pylint: disable=too-many-instance-attributes,too-few-public-methods
    """Publishes Home Assistant discovery configs for the readings"""

    def __init__(self, publish_topic: Callable, topic: str, *, prefix: str = "homeassistant",
                 name: Optional[str] = None, expire_after: int = 120):
        """
        publish_topic: callable(full_topic, payload_dict, retain)
        topic:         sqm-le-tcp2mqtt topic prefix, e.g. sqm-le
        expire_after:  seconds without a reading before an entity is unavailable
        """
        self.publish_topic = publish_topic
        self.topic = topic.rstrip("/")
        self.prefix = prefix.rstrip("/")
        self.node = node_id(self.topic)
        self.name = name or default_name(self.topic)
        self.expire_after = expire_after
        self.sent: Dict[str, dict] = {}

    def update(self, readings, info: Optional[UnitInfo]):
        """Publish the configs that are new or changed, for the readings of a cycle"""
        device = { 'identifiers': [ self.node ], 'name': self.name,
                   'manufacturer': "Unihedron", 'model': "SQM-LE" }
        if info:
            device['sw_version'] = str(info.feature)
            device['serial_number'] = str(info.serial)
        for key, fields in ENTITIES.items():
            if key not in readings:
                continue
            cfg = {
                'unique_id': f"{self.node}_{key}",
                'state_topic': f"{self.topic}/{key}",
                'value_template': "{{ value_json.value }}",
                'availability_topic': f"{self.topic}/availability",
                'expire_after': self.expire_after,
                'device': device,
                'origin': { 'name': 'sqm-le-tcp2mqtt', 'sw_version': __version__,
                            'support_url': REPO },
                **fields }
            topic = f"{self.prefix}/sensor/{self.node}/{key}/config"
            if self.sent.get(topic) != cfg:
                self.publish_topic(topic, cfg, True)
                self.sent[topic] = cfg
