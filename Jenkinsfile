// labtracker's pipeline: run the checks and build the image once, side by
// side, then scan the image and publish it. Later stages deliver that
// same image.
//
// It runs on the Jenkins defined in https://github.com/omkar/ci-platform.
// The agent has the Docker CLI and nothing else, so every tool runs in a
// container: the checks in the "check" image from the Dockerfile, with
// this checkout mounted into it.

// Runs a command in the check image, on this checkout, next to the
// throwaway database.
def check(String command) {
    sh """
        docker run --rm --network "\$RUN_ID" \\
            --volumes-from "\$(hostname)" --workdir "\$WORKSPACE" \\
            --user "\$(id -u):\$(id -g)" -e HOME=/tmp -e PYTHONPATH=src \\
            -e TEST_DATABASE_URL="postgresql://postgres:postgres@db:5432/labtracker_test" \\
            "labtracker-check:\$GIT_SHA" ${command}
    """
}

pipeline {
    agent { label 'docker' }

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 30, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
        timestamps()
    }

    environment {
        // The scanners are pinned by digest, not only by tag. A tag can
        // be pointed at different code, and Trivy's were in March 2026.
        TRIVY_IMAGE = 'aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36'
        OSV_IMAGE = 'ghcr.io/google/osv-scanner:v2.7.1@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde'
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_SHA = sh(returnStdout: true, script: 'git rev-parse HEAD').trim()
                    // A name for this run's network and database, so two
                    // branches building at once don't collide.
                    env.RUN_ID = "lt-${env.BUILD_TAG}".replaceAll('[^A-Za-z0-9_.-]', '-').toLowerCase()
                }
            }
        }

        stage('Prepare') {
            steps {
                // A throwaway Postgres for the storage and page tests,
                // kept in memory. Made-up data only. The checks reach it
                // as "db": a branch name can make the container's own
                // name too long to be a host name.
                sh '''
                    docker network create "$RUN_ID"
                    docker run -d --name "$RUN_ID-db" --network "$RUN_ID" --network-alias db \
                        --tmpfs /var/lib/postgresql/data \
                        -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=labtracker_test \
                        postgres:16
                '''
                // Postgres starts while the check image builds.
                sh 'docker build --target check -t "labtracker-check:$GIT_SHA" .'
                sh '''
                    for i in $(seq 1 300); do
                        docker exec "$RUN_ID-db" pg_isready -q -h 127.0.0.1 -U postgres && exit 0
                        sleep 0.2
                    done
                    echo "Postgres did not start." >&2
                    exit 1
                '''
            }
        }

        stage('Check and build') {
            // The checks and the image build don't wait for each other.
            // If one fails the rest stop, and nothing below this runs.
            failFast true
            parallel {
                stage('Lint') {
                    steps { check('ruff check .') }
                }
                stage('Types') {
                    steps { check('mypy') }
                }
                stage('Tests') {
                    steps {
                        sh 'mkdir -p reports'
                        // On every core, a test file at a time.
                        check('pytest -q -rs -n auto --dist loadfile --junitxml=reports/junit.xml --cov --cov-report=term --cov-report=xml:reports/coverage.xml --cov-fail-under=90')
                    }
                    post {
                        always {
                            junit testResults: 'reports/junit.xml', allowEmptyResults: true
                            recordCoverage tools: [[parser: 'COBERTURA', pattern: 'reports/coverage.xml']]
                        }
                    }
                }
                stage('Build') {
                    steps {
                        // One image per commit, named by the commit. Later
                        // stages deliver this image and never build another.
                        sh '''
                            docker build -t "labtracker:$GIT_SHA" \
                                --label "org.opencontainers.image.revision=$GIT_SHA" .
                        '''
                    }
                }
            }
        }

        stage('Scan') {
            parallel {
                stage('Image') {
                    steps {
                        // Trivy reads the image from the Docker daemon. A
                        // high or critical finding fails the run if a fix
                        // exists. One with no fix yet can't be acted on,
                        // and Debian always carries some, so those don't.
                        // To accept a finding for a while, list it in
                        // .trivyignore with the reason.
                        sh '''
                            docker run --rm --volumes-from "$(hostname)" --workdir "$WORKSPACE" \
                                -v trivy-cache:/root/.cache/trivy \
                                "$TRIVY_IMAGE" image --scanners vuln \
                                --severity HIGH,CRITICAL --ignore-unfixed \
                                --exit-code 1 --no-progress "labtracker:$GIT_SHA"
                        '''
                    }
                }
                stage('Dependencies') {
                    steps {
                        // OSV-Scanner checks every package in the lock
                        // file. Any known vulnerability fails the run.
                        sh '''
                            docker run --rm --volumes-from "$(hostname)" --workdir "$WORKSPACE" \
                                "$OSV_IMAGE" scan source --lockfile requirements.txt
                        '''
                    }
                }
            }
        }

        stage('Publish') {
            // Only main goes past this point. Other branches stop after
            // the scans.
            when { branch 'main' }
            steps {
                // REGISTRY and the registry-ci credential come from the
                // platform. The password is handed to this one step, is
                // masked in the log, and is not left on the agent.
                withCredentials([usernamePassword(credentialsId: 'registry-ci',
                        usernameVariable: 'REGISTRY_USER', passwordVariable: 'REGISTRY_PASSWORD')]) {
                    sh '''
                        export DOCKER_CONFIG="$WORKSPACE@tmp/docker-config"
                        mkdir -p "$DOCKER_CONFIG"
                        trap 'rm -rf "$DOCKER_CONFIG"' EXIT
                        printf '%s' "$REGISTRY_PASSWORD" \
                            | docker login --username "$REGISTRY_USER" --password-stdin "$REGISTRY"
                        docker tag "labtracker:$GIT_SHA" "$REGISTRY/labtracker:$GIT_SHA"
                        docker push "$REGISTRY/labtracker:$GIT_SHA"
                    '''
                }
                script {
                    // The digest names exactly these bytes. Staging and
                    // production are started from it, never from a tag.
                    env.IMAGE = sh(returnStdout: true, script: '''
                        docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' \
                            "$REGISTRY/labtracker:$GIT_SHA" | grep "^$REGISTRY/labtracker@" | head -n 1
                    ''').trim()
                    if (!env.IMAGE) {
                        error 'The registry gave no digest for the pushed image.'
                    }
                    writeFile file: 'image.txt', text: "${env.IMAGE}\n"
                    currentBuild.description = env.IMAGE
                }
                archiveArtifacts artifacts: 'image.txt', fingerprint: true
            }
        }
    }

    post {
        always {
            // The database and its network go, however the run ended.
            sh '''
                docker rm -f "$RUN_ID-db" > /dev/null 2>&1 || true
                docker network rm "$RUN_ID" > /dev/null 2>&1 || true
            '''
        }
    }
}
