"""Data-source adapters.

An adapter turns one external source into pharmacies / catalogue entries /
offers through ``sources.base``. To connect a pharmacy chain later, add a
DataSource row (kind="partner", with what it really provides) and a module
here that yields records; nothing else in the app changes.
"""
