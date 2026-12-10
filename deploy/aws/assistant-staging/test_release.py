import os
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"AWS_EC2_METADATA_DISABLED":"true", "GITHUB_RUN_ID":"1",
                             "GITHUB_RUN_ATTEMPT":"1", "STAGING_DASHBOARD_DIGEST":"sha256:"+"1"*64,
                             "STAGING_DASHBOARD_CONFIG":"sha256:"+"2"*64,
                             "STAGING_ASSISTANT_BACK_DIGEST":"sha256:"+"3"*64,
                             "STAGING_ASSISTANT_BACK_CONFIG":"sha256:"+"4"*64}):
    import release as rollout


class DashboardTaskTests(unittest.TestCase):
    def test_only_the_frontend_and_backend_content_change(self):
        prefix = f"{rollout.ACCOUNT}.dkr.ecr.{rollout.REGION}.amazonaws.com/"
        containers = [{"name": name, "image": prefix+name+":old", "cpu":64,
                       "environment":[{"name":"SHARED_CONFIG","value":"unchanged"}]}
                      for name in rollout.BASE_DIGESTS]
        actual = rollout.frontend_task_definition({"containerDefinitions":containers,"networkMode":"awsvpc",
                                                    "revision":40}, {"containerDefinitions","networkMode"})
        self.assertEqual(actual["networkMode"], "awsvpc")
        self.assertNotIn("revision",actual)
        for old, new in zip(containers,actual["containerDefinitions"]):
            name = old["name"]
            expected = {"frontend": rollout.IMAGE, "backend": rollout.BACK_IMAGE}.get(name, prefix+name+"@"+rollout.BASE_DIGESTS[name])
            self.assertEqual(new,{**old,"image":expected})
        self.assertTrue(all(c["image"].endswith(":old") for c in containers))

    def test_preserves_existing_public_sidecar_repository(self):
        components = [{"name": name, "image": "docker.io/library/nginx:1.28" if name == "cms" else "example.test/backend:old"}
                      for name in rollout.BASE_DIGESTS]
        actual = rollout.frontend_task_definition({"containerDefinitions": components}, {"containerDefinitions"})
        cms = next(item for item in actual["containerDefinitions"] if item["name"] == "cms")
        self.assertEqual(cms["image"], "docker.io/library/nginx@" + rollout.BASE_DIGESTS["cms"])

    def test_refuse_unexpected_sidecar(self):
        with self.assertRaisesRegex(RuntimeError,"Unexpected set"):
            rollout.frontend_task_definition({"containerDefinitions":[]},{"containerDefinitions"})


if __name__=="__main__":
    unittest.main()
