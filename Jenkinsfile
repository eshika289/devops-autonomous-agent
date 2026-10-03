pipeline {
    agent any

    stages {
        stage('Check Docker') {
            steps {
                withEnv(['PATH+DOCKER=/usr/local/bin']) {
                    sh 'docker version'
                    sh 'docker run --rm hello-world'
                }
            }
        }

        stage('Build Docker image') {
            steps {
                withEnv(['PATH+DOCKER=/usr/local/bin']) {
                    sh 'docker build -t app-image-build:v0.0.1 .'
                }
            }
        }
      
    }
}
