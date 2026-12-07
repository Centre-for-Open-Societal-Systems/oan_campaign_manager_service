// =============================================================================
//  Jenkinsfile: OAN Campaigns (Frappe app). One multibranch pipeline, the same shape as the
//  other OAN Frappe services.
//
//  main     -> build the image (Frappe v16 with oan_auth_service, oan_messaging_service and
//              oan_campaigns), push it, package the charts, deploy the `campaigns` release to the
//              dev cluster (ci/deploy-helm.sh) and, when the API or its gateway values changed, the
//              gateway routes (ci/deploy-gateway.sh).
//  staging  -> the same, with helm/environments/staging and the staging kubeconfig.
//  other    -> nothing (pull requests are tested by GitHub Actions).
//
//  Tag: <__version__>-<branch>.<build>, e.g. 0.1.0-main.12 (image tag = chart version).
//
//  Agent needs: docker (+buildx), aws cli v2, git, helm. Deploy agent (label oan-ci-deploy): helm,
//  kubectl and a route to the cluster API.
//  Credentials (Jenkins):
//    AWS_ACCOUNT_ID                  string: the account of the image registry (ECR)
//    oan-campaigns-git               username + token with read access to the private repositories
//                                    (this one and Centre-for-Open-Societal-Systems/oan_messaging_service)
//    oan-dev-kubeconfig              file: kubeconfig of the dev deployer
//    oan-qa-kubeconfig               file: kubeconfig of the staging deployer
//    oan-helm-fork-token             username + token with push access to oan-helm (chart publish)
//  `aws ecr get-login-password` uses the agent's AWS identity, which needs ECR push on ECR_REPO.
//
//  The connector: this build installs Centre-for-Open-Societal-Systems/oan_messaging_service, which keeps the
//  gateway failure fields (oan_failure_code, oan_provider_status) the statistics read.
// =============================================================================
pipeline {
  agent any

  options {
    timestamps()
    disableConcurrentBuilds()
    buildDiscarder(logRotator(numToKeepStr: '30'))
    timeout(time: 60, unit: 'MINUTES')
  }

  environment {
    AWS_REGION          = 'ap-south-1'
    FRAPPE_PATH         = 'https://github.com/frappe/frappe'
    FRAPPE_BRANCH       = 'version-16'
    ECR_REPO            = 'eoan/oan-campaigns/campaigns-service'
    CAMPAIGNS_NAMESPACE = 'campaigns'
    AUTH_REPO           = 'https://github.com/Centre-for-Open-Societal-Systems/oan_auth_service.git'
    AUTH_BRANCH         = 'develop'
    CONNECTOR_REPO      = 'https://github.com/Centre-for-Open-Societal-Systems/oan_messaging_service.git'
    CONNECTOR_BRANCH    = 'develop'
    CAMPAIGNS_REPO      = 'https://github.com/Centre-for-Open-Societal-Systems/oan_campaign_manager_service.git'
  }

  stages {
    stage('Resolve') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        script {
          def version = sh(returnStdout: true, script: "sed -n 's/^version:[[:space:]]*//p' init.yaml").trim()
          env.IMMUTABLE_TAG = "${version}-${env.BRANCH_NAME}.${env.BUILD_NUMBER}"
          env.DEPLOY_ENV = env.BRANCH_NAME == 'staging' ? 'staging' : 'dev'
          echo "branch=${env.BRANCH_NAME} tag=${env.IMMUTABLE_TAG} env=${env.DEPLOY_ENV}"
        }
      }
    }

    stage('Build and push image') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        sh 'bash ci/build-image.sh'
      }
    }

    stage('Package charts') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        sh 'bash ci/package-chart.sh'
        stash name: 'built-charts', includes: 'built-chart/**,built-gateway-chart/**'
      }
    }

    stage('Deploy') {
      when { beforeAgent true; anyOf { branch 'develop'; branch 'staging' } }
      agent { label 'oan-ci-deploy' }
      options { timeout(time: 45, unit: 'MINUTES') }
      steps {
        checkout scm
        unstash 'built-charts'
        withCredentials([file(credentialsId: env.BRANCH_NAME == 'staging' ? 'oan-qa-kubeconfig' : 'oan-dev-kubeconfig', variable: 'KUBECONFIG')]) {
          sh 'bash ci/deploy-helm.sh'
        }
      }
    }

    stage('Deploy gateway') {
      when { beforeAgent true; anyOf { branch 'develop'; branch 'staging' } }
      agent { label 'oan-ci-deploy' }
      options { timeout(time: 15, unit: 'MINUTES') }
      steps {
        checkout scm
        unstash 'built-charts'
        withCredentials([file(credentialsId: env.BRANCH_NAME == 'staging' ? 'oan-qa-kubeconfig' : 'oan-dev-kubeconfig', variable: 'KUBECONFIG')]) {
          sh 'bash ci/deploy-gateway.sh'
        }
      }
    }

    // Adds the archives built by 'Package charts' to repository/<develop|staging>/ of oan-helm, only after
    // the deploys succeeded. UNSTABLE, not failed: the release is already installed.
    stage('Publish charts') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        unstash 'built-charts'
        catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
          withCredentials([usernamePassword(credentialsId: 'oan-helm-fork-token', usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
            sh 'python3 ci/package_chart.py publish'
            sh 'python3 ci/package_chart.py gateway-publish'
          }
        }
      }
    }
  }
}
