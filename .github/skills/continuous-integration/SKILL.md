When you want to get information about Jenkins resources, follow these instructions:

- Use the following command to load your Jenkins credentials: `source ./.env`
- DO NOT PROCEED IF JENKINS_USER is not `devops-agent`
- Use the following api call to validate your credentials before proceeding: `curl -u $JENKINS_USER:$JENKINS_TOKEN $JENKINS_URL/api/json`.
- NEVER ATTEMPT TO MODIFY OR DELETE ANY RESOURCES. NEVER ATTEMPT TO TRIGGER BUILDS. The devops-agent has read-only access to Jenkins resources, so you can use it to gather information about Jenkins resources.