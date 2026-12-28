# CI/CD quality gates and release controls

The `Quality Gates and Release` workflow validates pull requests to `main` and publishes the tested backend image to Docker Hub after a successful push. Site deployments use Amazon ECS. Use the AWS release workflow for the approved application revision and target environment.

## Blocking quality gates

| Gate | Enforcement |
|---|---|
| Python formatting | Black check |
| Python linting | Ruff check |
| Python static types | Mypy with Django settings loaded |
| Django correctness | System check, migration-drift check and a clean CI migration |
| Test suites | Unit, integration, permission, payment and full regression suites |
| Frontend correctness | ESLint, TypeScript, production build and Node tests |
| Accessibility | Pa11y against home, courses, contact, login and registration at WCAG 2 AA |
| Lighthouse | Performance 85%, accessibility 95%, best practices 90%, SEO 90%, plus Core Web Vitals lab budgets |
| Dependency security | `pip-audit` and `npm audit` with critical findings blocking |
| Secret security | Full-history Gitleaks scan |
| Container quality | Docker Compose validation and a clean production-image build |
| Container security | Trivy blocks critical image vulnerabilities |
| Supply-chain record | CycloneDX JSON SBOM plus BuildKit provenance/SBOM attestations |

The container and image publishing jobs use normal successful-job dependencies. They do not use `always()`, so a failed or cancelled critical gate prevents image publication. Report uploads may use `always()` because they do not release software.

## GitHub repository protection

Configure the following settings in the GitHub repository before enabling deployments:

1. Protect `main` and require a pull request.
2. Require the `Python quality and Django checks`, `Frontend, accessibility, and Lighthouse`, `Dependency vulnerability gates`, `Repository secret scan`, and `Docker, Compose, image scan, and SBOM` checks.
3. Require branches to be current before merging and dismiss approvals when new commits arrive.
4. Prevent force pushes and branch deletion.
5. Enable GitHub secret scanning and push protection when available.
6. Create a Docker Hub access token with read/write permission for the `bethuelm/amaris-mathematics-academy` repository.

## Docker Hub publishing

Create this GitHub Actions repository secret:

- `DOCKERHUB_TOKEN`: a Docker Hub personal access token with permission to push to `bethuelm/amaris-mathematics-academy`

The Docker Hub username is fixed to `bethuelm` in the workflow. Never store the Docker Hub password or access token in source code, repository variables, workflow logs or image layers.

After every successful push to `main`, the workflow publishes these Linux `amd64` and `arm64` tags:

- `bethuelm/amaris-mathematics-academy:<full-commit-sha>`
- `bethuelm/amaris-mathematics-academy:latest`
- `bethuelm/amaris-mathematics-academy:frontend-<full-commit-sha>`
- `bethuelm/amaris-mathematics-academy:frontend-latest`

The first two are the Django backend, and the `frontend-` tags are the website pages (port 3000). The website reads `SITE_URL`, `CMS_API_URL`, `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` when it starts, so no address or key is stored in the image. For example:

```bash
docker run -p 3000:3000 --env-file frontend/.env bethuelm/amaris-mathematics-academy:frontend-latest
```

The Docker Hub tags are build outputs. Amazon ECS uses the reviewed Amazon ECR image digest for the target environment.

## Amazon ECS release flow

1. Confirm the AWS account, region, cluster, service, deployed revision and current service health.
2. Build and scan the exact approved application revision, then publish it to Amazon ECR by digest.
3. Verify a recovery point and apply compatible migrations once before moving traffic.
4. Verify the candidate in AWS staging. Check the site, Django Admin, booking and payment workflows, and Celery.
5. Promote through the protected production environment, with a known healthy rollback revision and passing health checks.

Production evidence requirements are defined in [the acceptance criteria](ACCEPTANCE_CRITERIA.md).
