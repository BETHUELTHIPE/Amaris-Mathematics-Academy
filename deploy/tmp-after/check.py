"""TEMPORARY, look only: is staging healthy after the release? Prints page addresses and status codes only."""
import ssl, urllib.request, urllib.error
import boto3
O = "https://16.171.164.5"
class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None
op = urllib.request.build_opener(Stay, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
for p in ("/", "/health/live/", "/health/ready/", "/login", "/register", "/courses", "/book-online-live-class", "/payments/pending", "/payments/failed", "/payments/cancelled", "/dashboard", "/dashboard/orders", "/admin/login/", "/api/v1/student/live-classes/bookings/x/checkout/"):
    try: code = op.open(O + p, timeout=20).status
    except urllib.error.HTTPError as x: code = x.code
    except OSError as x: code = type(x).__name__
    print("AFTER", p, code)
ecs = boto3.client("ecs", region_name="eu-north-1")
for s in ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless", "amaris-staging-singleton-jobs", "amaris-staging-valkey-recovery"])["services"]:
    print("AFTER", s["serviceName"], s["taskDefinition"].rsplit(":", 1)[1], s["runningCount"], "of", s["desiredCount"], "rollouts", len(s["deployments"]))
