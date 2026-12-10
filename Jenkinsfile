// labtracker's pipeline. The steps are in the shared library of the
// Jenkins it runs on, https://github.com/omkar/ci-platform, in
// vars/pythonServicePipeline.groovy: check, build, scan and publish, then
// on main deliver the image to staging and, once approved, to production.
//
// What this repo brings to it: the Dockerfile with its "check" stage,
// requirements.txt, the two compose files, and scripts/deploy.sh.
@Library('ci-platform') _

pythonServicePipeline(
    image: 'labtracker',
    pythonVersion: '3.12',
    coverageFloor: 90,
    healthPath: '/health',
)
