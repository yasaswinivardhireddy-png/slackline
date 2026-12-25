// Nightly regression of all blocks. CI runs this file on a real Jenkins (see deploy/jenkins).
pipeline {
    agent any

    options {
        timeout(time: 60, unit: 'MINUTES')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '30'))
    }

    triggers { cron('H 1 * * *') }

    parameters {
        string(name: 'SEEDS', defaultValue: '10', description: 'Simulation seeds for each block')
        string(name: 'TOLERANCE', defaultValue: '2', description: 'Allowed PPA growth in percent')
    }

    environment {
        SLACKLINE_DB = "sqlite:///${env.WORKSPACE}/slackline.db"
        SLACKLINE_ROOT = "${env.WORKSPACE}"
        PYTHONPATH = "${env.WORKSPACE}/src"
        SEED_COUNT = "${params.SEEDS ?: '10'}"  // The first build of a job has no parameters yet.
        PPA_TOLERANCE = "${params.TOLERANCE ?: '2'}"
    }

    stages {
        stage('Checks') {
            parallel {
                stage('Unit tests') {
                    steps { sh 'python3 -m pytest tests/test_core.py -q --junitxml=unit.xml' }
                    post { always { junit 'unit.xml' } }
                }
                stage('Log triage') {
                    steps { sh 'perl -c tools/triage.pl && prove tests/triage.t' }
                }
            }
        }
        stage('Regression') {
            steps {
                sh 'rm -rf logs && slackline regress --seeds "$SEED_COUNT" --revision "$GIT_COMMIT" --logs logs --out regression.json'
            }
            post {
                failure { sh 'perl tools/triage.pl logs || true' }
                always { archiveArtifacts artifacts: 'regression.json, logs/**', allowEmptyArchive: true }
            }
        }
        stage('PPA gate') {
            steps { sh 'slackline ppa --golden results/ppa_golden.json --tolerance "$PPA_TOLERANCE" --out ppa.json' }
            post { always { archiveArtifacts artifacts: 'ppa.json', allowEmptyArchive: true } }
        }
    }
}
