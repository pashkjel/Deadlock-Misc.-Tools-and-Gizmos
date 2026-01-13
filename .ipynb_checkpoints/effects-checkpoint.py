def mystic_burst(context):
    # context is a dict you define: ability damage, level, spirit power, etc.
    dmg = context["ability_damage"]
    return 40.0 if dmg > 80.0 else 0.0