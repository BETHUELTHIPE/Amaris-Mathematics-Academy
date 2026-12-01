# Lighthouse results and AWS deployments

The Lighthouse notification workflow emails GitHub Actions results using the protected Gmail notification settings. The manual workflow input sends a test only when explicitly selected. ECS deployments are recorded by the AWS release workflow, and deployment health alarms use CloudWatch and SNS.

GitHub logs contain the workflow result and step evidence. The AWS staging release must verify website health and the active ECS task revisions before reporting a successful deployment.
