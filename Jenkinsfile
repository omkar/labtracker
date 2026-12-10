// labtracker's pipeline: run the checks, then build the image.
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

        stage('Check') {
            stages {
                stage('Prepare') {
                    steps {
                        sh 'docker build --target check -t "labtracker-check:$GIT_SHA" .'
                        // A throwaway Postgres for the storage and page
                        // tests. Made-up data only. The checks reach it as
                        // "db": a branch name can make the container's own
                        // name too long to be a host name.
                        sh '''
                            docker network create "$RUN_ID"
                            docker run -d --name "$RUN_ID-db" --network "$RUN_ID" --network-alias db \
                                -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=labtracker_test \
                                postgres:16
                            for i in $(seq 1 60); do
                                docker exec "$RUN_ID-db" pg_isready -q -h 127.0.0.1 -U postgres && exit 0
                                sleep 1
                            done
                            echo "Postgres did not start." >&2
                            exit 1
                        '''
                    }
                }
                stage('Lint') {
                    steps { check('ruff check .') }
                }
                stage('Types') {
                    steps { check('mypy') }
                }
                stage('Tests') {
                    steps {
                        sh 'mkdir -p reports'
                        check('pytest -q -rs --junitxml=reports/junit.xml --cov --cov-report=term --cov-report=xml:reports/coverage.xml --cov-fail-under=90')
                    }
                    post {
                        always {
                            junit testResults: 'reports/junit.xml', allowEmptyResults: true
                            recordCoverage tools: [[parser: 'COBERTURA', pattern: 'reports/coverage.xml']]
                        }
                    }
                }
            }
            post {
                always {
                    sh '''
                        docker rm -f "$RUN_ID-db" > /dev/null 2>&1 || true
                        docker network rm "$RUN_ID" > /dev/null 2>&1 || true
                    '''
                }
            }
        }

        stage('Build') {
            steps {
                // One image per commit, named by the commit. Later stages
                // deliver this image and never build another.
                sh '''
                    docker build -t "labtracker:$GIT_SHA" \
                        --label "org.opencontainers.image.revision=$GIT_SHA" .
                '''
            }
        }
    }
}
