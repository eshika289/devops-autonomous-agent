#!/usr/bin/env python3
"""Log in to AWS, assume a role, and securely save its temporary credentials."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run_aws(arguments, *, capture_output=False):
	result = subprocess.run(
		["aws", *arguments],
		check=False,
		capture_output=capture_output,
		text=True,
	)
	if result.returncode:
		if capture_output and result.stderr:
			print(result.stderr, file=sys.stderr, end="")
		raise SystemExit(result.returncode)
	return result.stdout if capture_output else ""


def save_credentials(path, credentials):
	output_path = Path(path).expanduser()
	output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
	file_descriptor, temporary_path = tempfile.mkstemp(
		prefix=f".{output_path.name}.", dir=output_path.parent
	)
	try:
		os.fchmod(file_descriptor, 0o600)
		with os.fdopen(file_descriptor, "w", encoding="utf-8") as output_file:
			json.dump(credentials, output_file)
			output_file.write("\n")
		os.replace(temporary_path, output_path)
	except Exception:
		try:
			os.unlink(temporary_path)
		except FileNotFoundError:
			pass
		raise
	return output_path


def configure_default_role(args):
	settings = [
		("role_arn", args.role_arn),
		("source_profile", args.profile),
		("role_session_name", args.role_session_name),
	]
	if args.duration_seconds is not None:
		settings.append(("duration_seconds", str(args.duration_seconds)))
	if args.region:
		settings.append(("region", args.region))
	for key, value in settings:
		run_aws(["configure", "set", key, value, "--profile", "default"])


def main():
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--profile", default="support-agent", help="AWS CLI profile (default: support-agent)")
	parser.add_argument("--role-arn", required=True, help="ARN of the role to assume")
	parser.add_argument("--role-session-name", default="support-agent-session")
	parser.add_argument("--duration-seconds", type=int, help="Requested session duration")
	parser.add_argument("--region", help="AWS region to use during login")
	parser.add_argument("--remote", action="store_true", help="Use a browser on another device")
	parser.add_argument(
		"--output-file",
		default="~/.aws/assumed-role-credentials.json",
		help="Secure JSON credential file (default: ~/.aws/assumed-role-credentials.json)",
	)
	parser.add_argument(
		"--export",
		action="store_true",
		help="Also print process-format credentials to stdout",
	)
	args = parser.parse_args()

	if not shutil.which("aws"):
		parser.error("AWS CLI v2.32.0 or newer must be installed and available on PATH")

	login_arguments = ["login", "--profile", args.profile]
	if args.region:
		login_arguments.extend(["--region", args.region])
	if args.remote:
		login_arguments.append("--remote")

	login_output = run_aws(login_arguments, capture_output=args.export)
	if args.export and login_output:
		print(login_output, file=sys.stderr, end="")

	identity_text = run_aws(
		["sts", "get-caller-identity", "--profile", args.profile, "--output", "json"],
		capture_output=True,
	)
	identity = json.loads(identity_text)
	assume_role_arguments = [
		"sts",
		"assume-role",
		"--profile",
		args.profile,
		"--role-arn",
		args.role_arn,
		"--role-session-name",
		args.role_session_name,
		"--output",
		"json",
	]
	if args.duration_seconds is not None:
		assume_role_arguments.extend(["--duration-seconds", str(args.duration_seconds)])
	if args.region:
		assume_role_arguments.extend(["--region", args.region])

	assumed_role = json.loads(run_aws(assume_role_arguments, capture_output=True))
	role_credentials = assumed_role["Credentials"]
	process_credentials = {
		"Version": 1,
		"AccessKeyId": role_credentials["AccessKeyId"],
		"SecretAccessKey": role_credentials["SecretAccessKey"],
		"SessionToken": role_credentials["SessionToken"],
		"Expiration": role_credentials["Expiration"],
	}
	output_path = save_credentials(args.output_file, process_credentials)
	configure_default_role(args)

	if args.export:
		print(json.dumps(process_credentials))
		status_stream = sys.stderr
	else:
		status_stream = sys.stdout
	print(f"Authenticated account {identity['Account']} as {identity['Arn']}.", file=status_stream)
	print(f"Assumed role {assumed_role['AssumedRoleUser']['Arn']}.", file=status_stream)
	print(f"Temporary credentials saved to {output_path}.", file=status_stream)
	print(f"Credentials expire at {role_credentials['Expiration']}.", file=status_stream)
	print("Bare AWS CLI commands now use this role through the default profile.", file=status_stream)
	if os.environ.get("AWS_PROFILE") not in (None, "", "default"):
		print(
			f"AWS_PROFILE is set to {os.environ['AWS_PROFILE']}; run 'unset AWS_PROFILE' "
			"for bare commands to use the default role profile.",
			file=status_stream,
		)


if __name__ == "__main__":
	main()
