When you want to get information about AWS resources, follow these instructions:

- Use the following command to retrieve your AWS credentials: `python3 get-aws-creds.py --role-arn arn:aws:iam::196010726438:role/support-agent-role --region <region>` with the AWS region you want to use. This will retrieve temporary credentials for the support-agent-role.  This script lives in the same folder as this SKILLS.md file.
- Always use the support-agent-role when retrieving your credentials. 
- Verify that your credentials are valid and using the support-agent-role by running the following command: `aws sts get-caller-identity`. DO NOT PROCEED IF YOU DETECT USING ANOTHER ROLE OR USER OR ACCOUNT besides `arn:aws:iam::196010726438:role/support-agent-role`.
- Once you've verified your credentials, you can use the AWS CLI to gather information about AWS resources.
- NEVER ATTEMPT TO MODIFY OR DELETE ANY RESOURCES. The support-agent-role has read-only access to AWS resources, so you can use it to gather information about AWS resources. 
