# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

'''
Finding, reading and decoding of the Unihedron SQM-LE ( Ethernet version )
See: https://github.com/AstronomyAcres/sqm-le-tcp2mqtt-py

Section numbers refer to the SQM-LE Operator's Manual. Only requests are sent:
nothing here changes a setting or the calibration of the unit.
'''

__version__ = "1.0.0"
__author__ = "Michael J. Kidd"

from dataclasses import dataclass
from typing import Dict, Optional
import math
import re
import socket
import time

PORT = 10001
DISCOVERY_PORT = 30718          # Lantronix XPort, section 6.1
FRESHNESS_FEATURE = 58          # first firmware with "r1x", section 3.1

FRESHNESS = { 'F': "frequency", 'P': "period", 'S': "stale" }

_NUM = r"([ -]?\d+\.\d+)"
# Any fields after the known ones are ignored: section 8.2.1 allows new ones
_READING = re.compile(rf"r,{_NUM}m,(\d+)Hz,(\d+)c,(\d+\.\d+)s,{_NUM}C"
                      rf"(?:,{_NUM}m,([FPS]))?(?:,.*)?$")
_UNIT = re.compile(r"i,(\d+),(\d+),(\d+),(\d+)(?:,.*)?$")
_CALIBRATION = re.compile(rf"c,{_NUM}m,(\d+\.\d+)s,{_NUM}C,{_NUM}m,{_NUM}C(?:,.*)?$")


class SQMException(Exception):
    """The device could not be read, or its reply is not SQM-LE data"""


@dataclass
class Reading:
    """Reply to "rx" or "r1x" ( tables 8.2 and 8.3 )"""
    mpsas: float                    # average of the last 8 readings in period mode
    frequency: int                  # Hz
    counts: int                     # sensor period, in 1 / 460800 s
    period: float                   # sensor period, s
    temperature: float              # at the light sensor, degC
    mpsas_raw: Optional[float] = None   # not averaged, "r1x" only
    freshness: Optional[str] = None     # one of FRESHNESS, "r1x" only


@dataclass
class UnitInfo:
    """Reply to "ix" ( table 8.7 )"""
    protocol: int
    model: int
    feature: int                    # the firmware version
    serial: int


@dataclass
class Calibration:
    """Reply to "cx" ( table 8.8 )"""
    light_offset: float             # mag/arcsec2
    dark_period: float              # s
    light_temperature: float        # degC
    sensor_offset: float            # mag/arcsec2
    dark_temperature: float         # degC


def _match(regex, line: str):
    match = regex.match(line.strip())
    if not match:
        raise SQMException(f"unexpected reply: {line[:100]!r}")
    return match.groups()


def parse_reading(line: str) -> Reading:
    """Decode a reading"""
    mpsas, freq, counts, period, temp, raw, fresh = _match(_READING, line)
    return Reading(float(mpsas), int(freq), int(counts), float(period), float(temp),
                   None if raw is None else float(raw), FRESHNESS.get(fresh))


def parse_fresh_reading(line: str) -> Reading:
    """
    Decode the reply to "r1x" only: a new connection can start with the late
    reply to the previous client, usually to its "rx"
    """
    reading = parse_reading(line)
    if reading.freshness is None:
        raise SQMException(f"not a reply to r1x: {line[:100]!r}")
    return reading


def parse_unit_info(line: str) -> UnitInfo:
    """Decode the unit information"""
    return UnitInfo(*map(int, _match(_UNIT, line)))


def parse_calibration(line: str) -> Calibration:
    """Decode the calibration information"""
    return Calibration(*map(float, _match(_CALIBRATION, line)))


def luminance(mpsas: float) -> float:
    """cd/m2, equation 2.1"""
    return 10.8e4 * 10 ** ( -0.4 * mpsas )


def nelm(mpsas: float) -> float:
    """Naked eye limiting magnitude, approximated with equation 2.3"""
    return 7.93 - 5 * math.log10(10 ** ( 4.316 - mpsas / 5 ) + 1)


def natural_sky_units(mpsas: float) -> float:
    """Brightness relative to a natural clear sky of 21.6 mag/arcsec2, section 2.1.3"""
    return 10 ** ( 0.4 * ( 21.6 - mpsas ) )


class Connection:
    """One TCP connection to the unit. Use it in a with statement, and only briefly"""

    def __init__(self, host: str, port: int, timeout: float):
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout)
        self.buffer = b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.sock.close()

    def request(self, command: str, parse):
        """
        Send a command; returns its parsed reply. Other lines, e.g. an interval
        report ( section 8.8 ), are skipped until the timeout.
        """
        self.sock.sendall(command.encode("ascii"))
        deadline = time.monotonic() + self.timeout
        problem = None
        while True:
            line, newline, rest = self.buffer.partition(b"\n")
            if newline:
                self.buffer = rest
                try:
                    return parse(line.decode("ascii", "replace"))
                except SQMException as exc:
                    problem = exc
                    continue
            left = deadline - time.monotonic()
            if left <= 0:
                raise problem or SQMException(f"no reply to {command!r}")
            self.sock.settimeout(left)
            try:
                data = self.sock.recv(1024)
            except socket.timeout:
                continue
            if not data:
                raise problem or SQMException("connection closed by the unit")
            self.buffer += data


class SQMLE: # pylint: disable=too-few-public-methods
    """Reads an SQM-LE over TCP"""

    def __init__(self, host: str, port: int = PORT, *, timeout: float = 5, attempts: int = 5,
                 retry_delay: float = 1):
        """
        The unit serves one connection at a time and refuses others, so the
        connection is closed after each read, and a failed read is tried again
        after retry_delay seconds.
        """
        self.host = host
        self.port = port
        self.timeout = timeout
        self.attempts = attempts
        self.retry_delay = retry_delay
        self.info: Optional[UnitInfo] = None
        self.calibration: Optional[Calibration] = None

    def read(self) -> Reading:
        """
        One decoded reading; raises SQMException. Also refreshes info and
        calibration, first and after a failure: it may be another unit then.
        """
        for attempt in range(1, self.attempts + 1):
            try:
                return self._read()
            except (OSError, SQMException) as exc:
                self.info = None
                if attempt == self.attempts:
                    raise SQMException(f"{self.host}:{self.port}: {exc}") from exc
                time.sleep(self.retry_delay)
        raise SQMException("no attempts")

    def _read(self) -> Reading:
        with Connection(self.host, self.port, self.timeout) as conn:
            info = self.info
            if info is None:
                info = conn.request("ix", parse_unit_info)
                self.calibration = conn.request("cx", parse_calibration)
            if info.feature >= FRESHNESS_FEATURE:
                reading = conn.request("r1x", parse_fresh_reading)
            else:
                reading = conn.request("rx", parse_reading)
            self.info = info
            return reading


def discover(broadcast: str = "255.255.255.255", wait: float = 3) -> Dict[str, str]:
    """
    Find Lantronix XPorts, as in the SQM-LE: { IP address: MAC address }.
    255.255.255.255 only reaches one network of a computer that has several;
    for another one, give its own broadcast address, e.g. 192.168.1.255.
    """
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(b"\x00\x00\x00\xf6", (broadcast, DISCOVERY_PORT))
        deadline = time.monotonic() + wait
        while ( left := deadline - time.monotonic() ) > 0:
            sock.settimeout(left)
            try:
                data, address = sock.recvfrom(1024)
            except socket.timeout:
                break
            if len(data) >= 30 and data[:4] == b"\x00\x00\x00\xf7":
                found[address[0]] = data[24:30].hex(":")
    return found
