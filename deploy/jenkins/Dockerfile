# Jenkins on top of the tool image, so that the pipeline has the same environment as engineers and CI.
FROM slackline
USER root
RUN apt-get update && apt-get install -y --no-install-recommends curl fontconfig && rm -rf /var/lib/apt/lists/*
COPY --from=jenkins/jenkins:lts-jdk21 /opt/java/openjdk /opt/java/openjdk
COPY --from=jenkins/jenkins:lts-jdk21 /usr/share/jenkins/jenkins.war /opt/jenkins-plugin-manager.jar /usr/share/jenkins/
ENV PATH=/opt/java/openjdk/bin:$PATH JENKINS_HOME=/var/jenkins_home CASC_JENKINS_CONFIG=/usr/share/jenkins/jenkins.yaml
RUN mkdir -p /var/jenkins_home/plugins && java -jar /usr/share/jenkins/jenkins-plugin-manager.jar --war /usr/share/jenkins/jenkins.war \
      --plugin-download-directory /var/jenkins_home/plugins --plugins workflow-aggregator git junit configuration-as-code job-dsl \
    && chown -R engineer /var/jenkins_home
COPY jenkins.yaml /usr/share/jenkins/jenkins.yaml
USER engineer
CMD ["java", "-Djenkins.install.runSetupWizard=false", "-Dhudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true", "-jar", "/usr/share/jenkins/jenkins.war"]
