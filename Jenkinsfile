// =============================================================================
//  Jenkinsfile: OAN Campaigns (Frappe app). One multibranch pipeline, the same shape as the
//  other OAN Frappe services.
//
//  develop  -> build the image (Frappe v16 with oan_auth_service, oan_messaging_service and
//              oan_campaigns), push it, package the chart with that image (ci/package_chart.py), deploy
//              the `campaigns` release to the dev cluster (ci/deploy-helm.sh) and the gateway routes
//              (ci/deploy-gateway.sh), then publish both charts to repository/develop/ of oan-helm.
//  staging  -> nothing is rebuilt: ci/package_chart.py promote takes develop's chart of this very source
//              tree and tags its image for staging, deployed with helm/environments/staging and the
//              staging kubeconfig, then publishes both charts to repository/staging/ of oan-helm.
//  main     -> nothing is rebuilt or deployed: staging's chart of this very source tree and its image get the release
//              candidate version, both charts go to repository/staging/ of oan-helm (where -rc versions belong), and
//              ci/package_chart.py release-uat opens the oan-helm pull request that moves the UAT release files
//              (environments/ati/oan-campaigns-service.chart and oan-campaigns-gateway.chart).
//  other    -> nothing (pull requests are tested by GitHub Actions).
//
//  Tag: develop <init.yaml version>-develop.<build>, staging <init.yaml version>-staging.<build>,
//  main <init.yaml version>-rc.<build>
//  (image tag = chart version).
//
//  Agent needs: docker (+buildx), aws cli v2, git, helm. Deploy agent (label oan-ci-deploy): helm,
//  kubectl and a route to the cluster API.
//  Credentials (Jenkins):
//    AWS_ACCOUNT_ID                  string: the account of the image registry (ECR)
//    oan-campaigns-git               username + token with read access to the private repositories
//                                    (this one and Centre-for-Open-Societal-Systems/oan_messaging_service)
//    oan-dev-kubeconfig              file: kubeconfig of the dev deployer
//    oan-qa-kubeconfig               file: kubeconfig of the staging deployer
//    oan-helm-fork-token             username + token with push access to oan-helm (chart publish, UAT release
//                                    pull request)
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
          env.IMMUTABLE_TAG = sh(returnStdout: true, script: 'python3 ci/package_chart.py version').trim()
          env.DEPLOY_ENV = env.BRANCH_NAME == 'staging' ? 'staging' : 'dev'
          echo "branch=${env.BRANCH_NAME} tag=${env.IMMUTABLE_TAG} env=${env.DEPLOY_ENV}"
        }
      }
    }

    stage('Build and push image') {
      when { branch 'develop' }
      steps {
        sh 'bash ci/build-image.sh'
      }
    }

    // develop: `package` with the image pinned by digest. staging: `promote` instead: develop's chart for this
    // source tree, its image also tagged for staging.
    stage('Package chart') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        script {
          env.IMAGE_TAG = env.IMMUTABLE_TAG
          env.SOURCE_COMMIT = sh(returnStdout: true, script: 'git rev-parse --verify HEAD').trim()
          env.COMMIT_SUBJECT = sh(returnStdout: true, script: 'git log -1 --pretty=%s').trim()
          def account = sh(returnStdout: true, script: 'aws sts get-caller-identity --query Account --output text').trim()
          env.IMAGE_REPOSITORY = "${account}.dkr.ecr.${env.AWS_REGION}.amazonaws.com/${env.ECR_REPO}"
          if (env.BRANCH_NAME == 'develop') {
            // The chart pins the image by digest, which the staging promotion needs to tag the same image.
            env.IMAGE_DIGEST = sh(returnStdout: true, script: 'aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_REPO" --image-ids imageTag="$IMMUTABLE_TAG" --query "imageDetails[0].imageDigest" --output text').trim()
          } else {
            // The workspace holds the staging branch only; promote needs the develop commits the chart index names.
            withCredentials([gitUsernamePassword(credentialsId: scm.userRemoteConfigs[0].credentialsId, gitToolName: 'Default')]) {
              sh 'git fetch --quiet --no-tags origin +refs/heads/develop:refs/remotes/origin/develop'
            }
          }
          sh "python3 ci/package_chart.py ${env.BRANCH_NAME == 'staging' ? 'promote' : 'package'}"
        }
        // The deploy stages run on the VPN deploy agent, which gets the archive from here.
        stash name: 'built-chart', includes: 'built-chart/**'
      }
    }

    // Package the routes chart (apisix/k8s) on every develop and staging build.
    stage('Package gateway chart') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        sh 'python3 ci/package_chart.py gateway-package'
        stash name: 'built-gateway-chart', includes: 'built-gateway-chart/**'
      }
    }

    stage('Deploy') {
      when { beforeAgent true; anyOf { branch 'develop'; branch 'staging' } }
      agent { label 'oan-ci-deploy' }
      options { timeout(time: 45, unit: 'MINUTES') }
      steps {
        checkout scm
        unstash 'built-chart'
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
        unstash 'built-gateway-chart'
        withCredentials([file(credentialsId: env.BRANCH_NAME == 'staging' ? 'oan-qa-kubeconfig' : 'oan-dev-kubeconfig', variable: 'KUBECONFIG')]) {
          sh 'bash ci/deploy-gateway.sh'
        }
      }
    }

    // Adds the archives built above to repository/<develop|staging>/ of oan-helm, only after the deploys
    // succeeded. UNSTABLE, not failed: the release is already installed.
    stage('Publish chart') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
          withCredentials([usernamePassword(credentialsId: 'oan-helm-fork-token', usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
            sh 'python3 ci/package_chart.py publish'
          }
        }
      }
    }

    stage('Publish gateway chart') {
      when { anyOf { branch 'develop'; branch 'staging' } }
      steps {
        catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
          withCredentials([usernamePassword(credentialsId: 'oan-helm-fork-token', usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
            sh 'python3 ci/package_chart.py gateway-publish'
          }
        }
      }
    }

    // main equals staging, so its image and charts exist already: they only get the -rc version. Merging the pull
    // request approves the release; oan-helm's environments/ati/install/campaigns.sh
    // then installs it with helm/environments/uat.
    stage('Release candidate charts') {
      when { branch 'main' }
      steps {
        script {
          env.IMMUTABLE_TAG = sh(returnStdout: true, script: 'python3 ci/package_chart.py version').trim()
          env.SOURCE_COMMIT = sh(returnStdout: true, script: 'git rev-parse --verify HEAD').trim()
          env.COMMIT_SUBJECT = sh(returnStdout: true, script: 'git log -1 --pretty=%s').trim()
          // The workspace holds main only; promote needs the staging and develop commits the chart index names.
          withCredentials([gitUsernamePassword(credentialsId: scm.userRemoteConfigs[0].credentialsId, gitToolName: 'Default')]) {
            sh 'git fetch --quiet --no-tags origin +refs/heads/staging:refs/remotes/origin/staging +refs/heads/develop:refs/remotes/origin/develop'
          }
        }
        sh 'python3 ci/package_chart.py promote'
        sh 'python3 ci/package_chart.py gateway-package'
        withCredentials([usernamePassword(credentialsId: 'oan-helm-fork-token', usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
          sh 'python3 ci/package_chart.py publish'
          sh 'python3 ci/package_chart.py gateway-publish'
        }
      }
    }

    stage('UAT release pull request') {
      when { branch 'main' }
      steps {
        withCredentials([usernamePassword(credentialsId: 'oan-helm-fork-token', usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
          sh 'python3 ci/package_chart.py release-uat'
        }
      }
    }
  }
}
