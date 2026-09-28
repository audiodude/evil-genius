"""Ableton Live Python Remote Script entry point."""


def create_instance(c_instance):
    from .surface import EvilGenius

    return EvilGenius(c_instance)
