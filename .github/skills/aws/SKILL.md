---
name: aws
description: Use when inspecting AWS resources with the AWS CLI. Requires temporary credentials for the support-agent-role.
---

When you need information about AWS resources:

- Retrieve temporary credentials for the requested region by running `python3 get-aws-creds.py --role-arn arn:aws:iam::196010726438:role/support-agent-role --region <region>`. The script is in this skill's folder.
- Always use the `support-agent-role` role. Do not use another role, user, or AWS account.
- Verify the active identity with `aws sts get-caller-identity`. Proceed only if the credentials are valid and the identity is using `arn:aws:iam::196010726438:role/support-agent-role`. Otherwise, stop and report the identity mismatch.
- After verification, use the AWS CLI to gather information needed for the request.
- AWS access is read-only. Never create, modify, or delete resources, or perform other write operations.
- Never print or log secret access keys, session tokens, or other credential values.
