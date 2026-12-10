# Jenkins next to GitHub Actions

Every change to labtracker is checked twice: by GitHub Actions
(`.github/workflows/ci.yml`) and by a Jenkins pipeline (the `Jenkinsfile`,
whose steps are the shared library in
[ci-platform](https://github.com/omkar/ci-platform)). This page sets the
two side by side: what each runs, where they are the same on purpose,
where they differ and why.

## What each one runs

| Step | Jenkins | GitHub Actions |
| --- | --- | --- |
| Lint, `ruff check .` | Yes | Yes |
| Types, `mypy` | Yes | Yes |
| Tests on every core, with a 90% coverage floor | Yes | Yes |
| The privacy blocklist test | Skipped. Jenkins is not given the blocklist | Yes. The blocklist is a repository secret |
| Build the image | Yes, once per commit | Yes, and it is thrown away with the runner |
| Start the stack and run the smoke test | On `main`, as the deploy to staging | On every pull request |
| Scan the image, Trivy | Yes | Yes |
| Scan the locked dependencies, OSV-Scanner | Yes | Yes |
| Publish the image to the registry | `main` only | No |
| Deploy to staging, wait for approval, deploy to production | `main` only | No |
| Put an environment back on an earlier image | A job of its own | No |

So Actions answers "is this change sound?" on every pull request, and
Jenkins answers that and then delivers what it checked.

## The same on purpose

- **The commands.** Both run `ruff check .`, `mypy`, and
  `pytest -n auto --dist loadfile --cov --cov-fail-under=90`.
- **The versions of what the app runs on.** Both install the versions
  in `requirements.txt`, so a test passes or fails on the same FastAPI
  and pdfplumber in both.
- **The scanners.** The same Trivy and OSV-Scanner images, pinned by
  digest, with the same flags: a high or critical finding in the image
  fails the run if a fix exists, and any known vulnerability in a locked
  package fails it.
- **The smoke test.** Both run `scripts/smoke_test.py` against a running
  stack.
- **The database.** A throwaway Postgres 16 that holds made-up data and
  is gone when the run ends.

The scanner pins are written in two places: `ci.yml` here, and
`vars/pythonServicePipeline.groovy` in ci-platform. Neither can read the
other, so a new scanner version is a change to both.

## Where they differ, and why

**Where the checks run.** Jenkins runs them in the `check` image built
from this repo's Dockerfile, so the tools are whatever the Dockerfile
says, on any machine. Actions runs them on GitHub's runner, with Python
from `setup-python` and Tesseract from Ubuntu's packages. Tesseract is
the one that shows: 5.3.0 in the image, 5.5.0 on the runner today. A
scan-reading test that passes in one and fails in the other would point
there first. The image is what ships, so Jenkins is the closer of the
two to production.

**How a run starts.** GitHub tells Actions the moment a pull request
opens or a commit lands. The Jenkins here runs on a laptop, which GitHub
cannot reach, so it looks for new commits every five minutes.

**What happens after the checks.** Jenkins publishes the image to Nexus
and deploys it, because the registry, staging and production all sit on
the machine Jenkins runs on. GitHub's runner cannot reach that machine,
so Actions stops at the checks. Given a registry and hosts that both
could reach, Actions could deliver as well, with an environment and
required reviewers in the place of Jenkins's approval step.

**Who may do what.** In Jenkins the `developer` account can start a
build, and only an administrator can approve a deploy to production or
start a rollback. In Actions that is the repository's own permissions:
who may push, who may merge, and who an environment asks for review.

**Secrets.** Jenkins keeps the registry password in its credential
store and hands it to the one step that needs it. The key that starts
the build agent is kept where no pipeline can ask for it. Actions has
repository secrets, which is how the privacy blocklist reaches it.

**Reuse.** The Jenkins pipeline is a shared library, so this repo's
`Jenkinsfile` is one call with four settings, and a change to the
pipeline is made once for every application. The Actions workflow is
written out in this repo. Its way of sharing would be a reusable
workflow, which labtracker does not need while it is the only caller.

**What a run leaves behind.** Jenkins keeps a test report and a
coverage record for each run, and each `main` run shows the digest it
published. In Actions the results are lines in the log.

**What is kept between runs.** The Jenkins agent keeps its Docker layers,
so after a change to the code the check image is reused and the app
image takes a few seconds. A GitHub runner starts empty each time, so it
installs the tools and builds the image from nothing.

**What there is to look after.** Actions has nothing to run. Jenkins is
a controller, 83 pinned plugins, an agent and a registry, with their
upgrades and their data. ci-platform defines all of it as code so that
it can be deleted and brought back the same, which makes the work
smaller and does not make it go away.

## How long each takes

Measured in December 2026. Jenkins was on a four-core machine with a
warm Docker cache. Actions was on GitHub's standard Linux runner.

| | Jenkins | GitHub Actions |
| --- | --- | --- |
| The tests alone | 28 s | 34 s |
| Checks, image build, scans and publish, after a change to the code | 40 s | |
| The `test` job: set-up, lint, types, tests | | 91 s |
| The `image` job: build, stack, smoke test, scans | | 86 s |
| Deploy to staging and smoke test | 9 s | |
| Whole run, from start to a result | About 50 s to staging, then it waits for approval | 91 s, the two jobs side by side |

Most of the gap is set-up. The runner spends about a minute installing
tools and building the image from nothing, and Jenkins has both from
the run before.

## Keeping them in step

A check that runs in one should run in the other. When a check changes,
change `ci.yml` here and the library in ci-platform in the same piece of
work, and say so in both pull requests. A pull request shows the result
from Actions. Jenkins has the last word on what is published and
deployed, since only it does those.
