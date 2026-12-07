"""Package the campaigns charts with this build's image, and publish the archives to oan-helm.

Run by ci/package-chart.sh ("Package charts") and the Jenkins stages "Publish chart" and "Publish gateway chart":

    package_chart.py package           writes built-chart/oan-campaigns-service-<version>.tgz
    package_chart.py gateway-package   writes built-gateway-chart/oan-campaigns-gateway-<version>.tgz, the routes chart of apisix/k8s
    package_chart.py publish           adds the service archive to repository/<channel>/ of oan-helm
    package_chart.py gateway-publish   adds the gateway archive to repository/<channel>/ of oan-helm

The version is the image tag, <version of init.yaml>-<branch>.<BUILD_NUMBER> (develop or staging). The Chart.yaml
annotations and the publisher come from scripts/ci of oan-helm, so these charts are listed like the other OAN charts.
The frappe-service dependency is vendored in helm/oan-campaigns-service/charts, so nothing is downloaded.

package needs IMAGE_REPOSITORY (registry/repository, no tag), IMAGE_TAG, SOURCE_COMMIT, BRANCH_NAME and COMMIT_SUBJECT.
publish needs GH_TOKEN with push access to oan-helm. DRY_RUN=1 publishes nothing. Standard library only.

Exit codes: 0 done (or already published by an earlier run of this commit), 1 failure, 3 no credential.
"""

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHART = "oan-campaigns-service"
GATEWAY_CHART = "oan-campaigns-gateway"
SOURCE_REPOSITORY = "Centre-for-Open-Societal-Systems/oan_campaign_manager_service"
OAN_HELM_SLUG = "Centre-for-Open-Societal-Systems/oan-helm"
OAN_HELM = "https://github.com/%s.git" % OAN_HELM_SLUG
ALREADY_PUBLISHED = 4
OUTPUT = ROOT / "built-chart"
GATEWAY_OUTPUT = ROOT / "built-gateway-chart"
ENVIRONMENTS = {"develop": "dev", "staging": "staging"}


def run(command, cwd=None):
	return subprocess.run(command, cwd=str(cwd or ROOT), check=True, stdout=subprocess.PIPE, text=True).stdout


def load_generic(work):
	"""oan-helm's scripts/ci (main), without its repository/ archives."""
	target = work / "oan-helm"
	run(["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", OAN_HELM, str(target)])
	run(["git", "sparse-checkout", "set", "scripts/ci"], cwd=target)
	scripts = target / "scripts/ci"
	sys.path.insert(0, str(scripts))
	import package_chart as generic  # oan-helm's, fetched above

	return generic, scripts


def deploy_env(env):
	if env["BRANCH_NAME"] not in ENVIRONMENTS:
		raise ValueError("only develop and staging package the charts, not %s" % env["BRANCH_NAME"])
	return ENVIRONMENTS[env["BRANCH_NAME"]]


def annotations(env, release, overlay):
	return {
		"oan.org/source-repository": SOURCE_REPOSITORY,
		"oan.org/source-commit": env["SOURCE_COMMIT"],
		"oan.org/source-subject": env.get("COMMIT_SUBJECT", "")[:200],
		"oan.org/release-name": release,
		"oan.org/release-namespace": "campaigns",
		"oan.org/values-overlay": "helm/environments/%s/%s.yaml" % (deploy_env(env), overlay),
	}


def package_chart(env, work, source, name, output, release, overlay, image=False):
	generic, _ = load_generic(work)
	version = env["IMAGE_TAG"]
	chart = work / name
	shutil.copytree(str(source), str(chart))
	if image:
		values = chart / "values.yaml"
		values.write_text(
			generic.set_image(
				values.read_text(encoding="utf-8"), "frappe.image", env["IMAGE_REPOSITORY"], version
			),
			encoding="utf-8",
		)
	metadata = chart / "Chart.yaml"
	metadata.write_text(
		generic.annotate(metadata.read_text(encoding="utf-8"), annotations(env, release, overlay)),
		encoding="utf-8",
	)
	shutil.rmtree(str(output), ignore_errors=True)
	output.mkdir()
	run(
		[
			"helm",
			"package",
			str(chart),
			"--version",
			version,
			"--app-version",
			version,
			"--destination",
			str(output),
		]
	)
	print("packaged %s-%s.tgz" % (name, version))
	return 0


def package_build(env, work):
	return package_chart(
		env, work, ROOT / "helm" / CHART, CHART, OUTPUT, "campaigns", "oan-campaigns-service", image=True
	)


def gateway_package_build(env, work):
	return package_chart(
		env,
		work,
		ROOT / "apisix" / "k8s",
		GATEWAY_CHART,
		GATEWAY_OUTPUT,
		"campaigns-gateway",
		"oan-campaigns-gateway",
	)


def published_commit(env, name, chart):
	"""oan.org/source-commit of the archive already in repository/<channel>/ of oan-helm, or None."""
	request = urllib.request.Request(
		"https://api.github.com/repos/%s/contents/repository/%s/%s"
		% (OAN_HELM_SLUG, env["BRANCH_NAME"], name),
		headers={
			"Accept": "application/vnd.github.raw",
			"Authorization": "Bearer " + env.get("GH_TOKEN", ""),
		},
	)
	try:
		with urllib.request.urlopen(request) as response:
			data = response.read()
		with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
			text = archive.extractfile("%s/Chart.yaml" % chart).read().decode("utf-8")
	except (OSError, KeyError, tarfile.TarError):
		return None
	match = re.search(r"oan\.org/source-commit: *\"?([0-9a-f]{7,40})", text)
	return match.group(1) if match else None


def publish_build(env, work, output=OUTPUT, chart=CHART):
	if env.get("DRY_RUN") != "1" and not env.get("GH_TOKEN"):
		print("FAIL: no GitHub credential: the chart was not published.")
		return 3
	archives = sorted(output.glob("*.tgz"))
	if len(archives) != 1:
		raise ValueError("expected the one archive of this build in %s" % output)
	_, scripts = load_generic(work)
	result = subprocess.run([sys.executable, str(scripts / "publish_chart.py"), str(archives[0])], env=env)
	if result.returncode == ALREADY_PUBLISHED:
		# Build numbers can repeat (job recreated), so a taken version is only fine if it holds this commit.
		if published_commit(env, archives[0].name, chart) == env["SOURCE_COMMIT"]:
			print("%s was published by an earlier run of this commit." % archives[0].name)
			return 0
		print(
			"FAIL: %s is already published for another commit; the chart was not published."
			% archives[0].name
		)
		return 1
	return result.returncode


def gateway_publish_build(env, work):
	return publish_build(env, work, GATEWAY_OUTPUT, GATEWAY_CHART)


def main(argv=None, env=None):
	argv = sys.argv[1:] if argv is None else argv
	env = dict(os.environ if env is None else env)
	actions = {
		"package": package_build,
		"publish": publish_build,
		"gateway-package": gateway_package_build,
		"gateway-publish": gateway_publish_build,
	}
	if len(argv) != 1 or argv[0] not in actions:
		print("usage: package_chart.py package|publish|gateway-package|gateway-publish")
		return 1
	work = Path(tempfile.mkdtemp(prefix="campaigns-chart-"))
	try:
		return actions[argv[0]](env, work)
	except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
		print("FAIL: %s: %s" % (error.__class__.__name__, error))
		return 1
	finally:
		shutil.rmtree(str(work), ignore_errors=True)


if __name__ == "__main__":
	sys.exit(main())
