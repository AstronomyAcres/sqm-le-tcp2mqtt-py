# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

"""Tests for the decoding and the connection to the SQM-LE"""
# pylint: disable=missing-function-docstring
import socket
import threading
import unittest
from unittest import mock

import SQMLE as sqm

# Replies in the format of firmware 80, with made-up values
UNIT = "i,00000004,00000003,00000080,00001234"
CAL = "c,00000019.95m,0000150.250s, 024.5C,00000008.71m, 025.5C"
DARK = "r, 21.84m,0000000000Hz,0002674696c,0000005.804s, 025.1C"
DARK_1 = DARK + ", 21.84m,P"


class FakeUnit:
    """An SQM-LE on localhost: 'replies' maps a command to the text it sends"""

    def __init__(self, replies, drop=0):
        self.replies = replies
        self.drop = drop                # connections to close without a reply
        self.commands = []
        self.connections = 0
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        """Serve one connection at a time, until close()"""
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                self.connections += 1
                if self.connections <= self.drop:
                    continue
                while command := conn.recv(64).decode():
                    self.commands.append(command)
                    for part in self.replies.get(command, ()):
                        conn.sendall(part.encode())

    def close(self):
        """Stop accepting"""
        self.server.close()


class ParseTest(unittest.TestCase):
    """Reply formats of the manual, and of firmware 80"""

    def test_reading(self):
        self.assertEqual(
            sqm.parse_reading("r, 06.70m,0000022921Hz,0000000020c,0000000.000s, 039.4C\r"),
            sqm.Reading(6.7, 22921, 20, 0.0, 39.4))
        self.assertEqual(sqm.parse_reading(DARK_1),
                         sqm.Reading(21.84, 0, 2674696, 5.804, 25.1, 21.84, "period"))
        self.assertEqual(sqm.parse_reading(DARK + ", 21.80m,S").freshness, "stale")

    def test_negative(self):
        reading = sqm.parse_reading(
            "r,-09.42m,0000005915Hz,0000000000c,0000000.000s,-007.5C,-09.40m,F")
        self.assertEqual((reading.mpsas, reading.temperature, reading.mpsas_raw),
                         (-9.42, -7.5, -9.4))
        self.assertEqual(reading.freshness, "frequency")

    def test_added_fields(self):
        self.assertEqual(sqm.parse_reading(DARK_1 + ",00001234").mpsas_raw, 21.84)
        reading = sqm.parse_reading(DARK + ",00001234")
        self.assertEqual((reading.temperature, reading.mpsas_raw), (25.1, None))

    def test_unit_and_calibration(self):
        self.assertEqual(sqm.parse_unit_info(UNIT), sqm.UnitInfo(4, 3, 80, 1234))
        self.assertEqual(sqm.parse_calibration(CAL),
                         sqm.Calibration(19.95, 150.250, 24.5, 8.71, 25.5))

    def test_invalid(self):
        for text in ("", UNIT, DARK[:-4], "r, 21.xxm,0000000000Hz"):
            with self.assertRaises(sqm.SQMException):
                sqm.parse_reading(text)

    def test_scales(self):
        self.assertAlmostEqual(sqm.natural_sky_units(21.6), 1)
        self.assertAlmostEqual(sqm.natural_sky_units(16.6), 100)
        self.assertAlmostEqual(sqm.luminance(20), 10.8e-4)
        self.assertAlmostEqual(sqm.nelm(21.58), 7.93 - 5 * 0.30103, 4)     # log(1 + 1)


class ReadTest(unittest.TestCase):
    """Reading over TCP"""

    def unit(self, replies, drop=0, **kwargs):
        fake = FakeUnit({ 'ix': [UNIT + "\r\n"], 'cx': [CAL + "\r\n"], **replies }, drop)
        self.addCleanup(fake.close)
        return fake, sqm.SQMLE("127.0.0.1", fake.port,
                               **{ 'timeout': 0.3, 'retry_delay': 0, **kwargs })

    def test_read(self):
        fake, unit = self.unit({ 'r1x': [DARK_1 + "\r\n"] })
        self.assertEqual(unit.read().mpsas, 21.84)
        self.assertEqual(unit.info.serial, 1234)
        self.assertEqual(unit.calibration.light_offset, 19.95)
        unit.read()
        # the unit is asked for its details once, and released after each read
        self.assertEqual(fake.commands, ["ix", "cx", "r1x", "r1x"])
        self.assertEqual(fake.connections, 2)

    def test_old_firmware(self):
        fake, unit = self.unit({ 'ix': [UNIT.replace("80", "57") + "\r\n"],
                                 'rx': [DARK + "\r\n"] })
        self.assertIsNone(unit.read().freshness)
        self.assertEqual(fake.commands[-1], "rx")

    def test_split_and_unrelated_lines(self):
        _, unit = self.unit({ 'ix': [DARK + ",00001234\r\n", UNIT[:9], UNIT[9:] + "\r\n"],
                              'r1x': [DARK_1[:20], DARK_1[20:], "\r\n"] })
        self.assertEqual(unit.read().period, 5.804)

    def test_late_reply_to_another_client(self):
        _, unit = self.unit({ 'r1x': ["r, 10.00m,0000000000Hz,0000000001c,0000000.000s, 001.0C\r\n",
                                      DARK_1 + "\r\n"] })
        self.assertEqual(unit.read().mpsas, 21.84)

    def test_retry(self):
        fake, unit = self.unit({ 'r1x': [DARK_1 + "\r\n"] }, drop=2)
        self.assertEqual(unit.read().mpsas, 21.84)
        self.assertEqual(fake.connections, 3)

    def test_failures(self):
        _, silent = self.unit({ 'r1x': [] }, attempts=1)
        _, garbage = self.unit({ 'r1x': ["what?\r\n"] }, attempts=2)
        closed, refused = self.unit({}, attempts=2)
        closed.close()
        for unit, text in ((silent, "no reply"), (garbage, "unexpected reply"), (refused, "")):
            with self.assertRaisesRegex(sqm.SQMException, text):
                unit.read()


class DiscoverTest(unittest.TestCase):
    """Finding the unit"""

    def test_discover(self):
        reply = bytes.fromhex("000000f7" + "00" * 20 + "0080a3123456")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(5)
            asked = []

            def answer():
                data, peer = sock.recvfrom(64)
                asked.append(data)
                sock.sendto(b"noise", peer)
                sock.sendto(reply, peer)

            thread = threading.Thread(target=answer, daemon=True)
            thread.start()
            with mock.patch.object(sqm, "DISCOVERY_PORT", sock.getsockname()[1]):
                self.assertEqual(sqm.discover("127.0.0.1", 0.3),
                                 { '127.0.0.1': "00:80:a3:12:34:56" })
            thread.join(5)
            self.assertEqual(asked, [b"\x00\x00\x00\xf6"])


if __name__ == "__main__":
    unittest.main()
