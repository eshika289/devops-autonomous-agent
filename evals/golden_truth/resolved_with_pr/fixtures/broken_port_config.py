def resolve_port(env):
	value = env.get("PORT")
	if value is None:
		return 8080
	return int(value)
