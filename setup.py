# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

"""Packaging for the SQM-LE library and sqm-le-tcp2mqtt"""
import re
from setuptools import setup

with open('SQMLE/__init__.py', encoding='utf-8') as init:
    VERSION = re.search(r'^__version__ = "([^"]+)"', init.read(), re.M).group(1)

setup(
    name='SQMLE',
    version=VERSION,
    description='SQM-LE to MQTT Publisher',
    url='https://github.com/AstronomyAcres/sqm-le-tcp2mqtt-py',
    author='Michael J. Kidd',
    license='AGPL-3.0-only',
    scripts=['sqm-le-tcp2mqtt.py'],
    packages=['SQMLE'],
    install_requires=['paho-mqtt'],
    python_requires='>=3.9',

    classifiers=[
        'Development Status :: 4 - Beta',
        'Intended Audience :: Science/Research',
        'Topic :: Scientific/Engineering :: Astronomy',
        'License :: OSI Approved :: GNU Affero General Public License v3',
        'Operating System :: POSIX :: Linux',
        'Programming Language :: Python :: 3',
    ],
)
