// Meghna on Azure Container Apps.
// One resource group holds the registry, the environment and two apps: `web` (nginx + built SPA,
// public) and `api` (uvicorn, internal only). The web image proxies /api to the api app over the
// environment's internal DNS, so the browser sees one origin. Postgres stays on Supabase.
//
// Region policy: every hop of a voice turn stays in India. `centralindia` is close to the owner's
// phone and to Sarvam's endpoints (api.sarvam.ai, India); Supabase should be an ap-south-1 project
// so the database hop is short too. A project in another region is the single biggest cost in a
// turn — measured at ~150 ms per round trip, ten per turn — so moving it is the first lever if the
// voice ever feels slow again. Nothing in the app depends on the region name; it is this parameter.
//
//   az deployment group create -g meghna-rg -f infra/main.bicep -p @<params file>

targetScope = 'resourceGroup'

@description('Region for every resource in this template.')
param location string = 'centralindia'

@description('Globally unique registry name, lowercase alphanumeric.')
param acrName string = 'meghnacr1'

@description('Image the web app runs (nginx serving dist/, proxying /api).')
param webImage string

@description('Image the api app runs (FastAPI + pipecat).')
param apiImage string

@description('SQLAlchemy DSN of the Supabase project. The pooler host must carry the project\'s own region (this one is Tokyo: aws-1-ap-northeast-1); a Mumbai pooler (aws-*-ap-south-1) fails with "tenant/user not found", because the project is not there.')
@secure()
param databaseUrl string

param azureApiKey string = ''

@description('Azure AI Foundry endpoint, e.g. https://meghna-ai-in.services.ai.azure.com')
param azureTextEndpoint string = 'https://meghna-ai-in.services.ai.azure.com'

@description('Deployment name on that endpoint, not the model family: gpt-oss-120b.')
param azureTextDeployment string = 'gpt-oss-120b'

@description('Leave empty to reuse the text endpoint.')
param azureVisionEndpoint string = 'https://meghna-ai-in.services.ai.azure.com'

@description('The camera deployment (gpt-4.1-mini, deployed as "vision").')
param azureVisionDeployment string = 'vision'

@description('azure,cerebras makes Azure primary; cerebras,azure swaps them.')
param llmPriority string = 'azure,cerebras'

@secure()
param cerebrasApiKey string = ''

@secure()
param sarvamApiKey string = ''

@description('Sarvam speech-to-text model (saaras).')
param sarvamSpeechModel string = 'saaras:v4'

@description('Sarvam text-to-speech model (bulbul).')
param sarvamTtsModel string = 'bulbul:v4-flash'

@description('Default TTS voice, used when the language has no entry in sarvamTtsSpeakers.')
param sarvamTtsSpeaker string = 'kavya_hi_conversational'

@description('Per-language TTS voices as lang=voice pairs, comma separated.')
param sarvamTtsSpeakers string = 'hi=kavya_hi_conversational,mr=ishita_mr_conversational,en=simran_enhi_customer'

param demoShopSlug string = 'meghna-kirana'
param apiCpu string = '0.5'
param apiMemory string = '1Gi'
param webCpu string = '0.25'
param webMemory string = '0.5Gi'

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: true
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'meghna-env'
  location: location
  properties: {}
}

resource apiApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'meghna-api'
  location: location
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8000
        transport: 'auto'
        // nginx reaches this app over http:// on the env's internal ingress. Without this the
        // ingress 301s to https://<internal fqdn>, which no browser can follow (and the app is
        // not public anyway).
        allowInsecure: true
      }
      secrets: [
        {
          name: 'registry-password'
          value: acr.listCredentials().passwords[0].value
        }
        {
          name: 'database-url'
          value: databaseUrl
        }
        {
          name: 'azure-api-key'
          value: azureApiKey
        }
        {
          name: 'cerebras-api-key'
          value: cerebrasApiKey
        }
        {
          name: 'sarvam-api-key'
          value: sarvamApiKey
        }
      ]
      registries: [
        {
          server: '${acrName}.azurecr.io'
          username: acr.listCredentials().username
          passwordSecretRef: 'registry-password'
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: {
            cpu: json(apiCpu)
            memory: apiMemory
          }
          env: [
            { name: 'PORT', value: '8000' }
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'AZURE_API_KEY', secretRef: 'azure-api-key' }
            { name: 'AZURE_TEXT_ENDPOINT', value: azureTextEndpoint }
            { name: 'AZURE_TEXT_DEPLOYMENT', value: azureTextDeployment }
            { name: 'AZURE_VISION_ENDPOINT', value: empty(azureVisionEndpoint) ? azureTextEndpoint : azureVisionEndpoint }
            { name: 'AZURE_VISION_DEPLOYMENT', value: azureVisionDeployment }
            { name: 'LLM_PRIORITY', value: llmPriority }
            { name: 'CEREBRAS_API_KEY', secretRef: 'cerebras-api-key' }
            { name: 'SARVAM_API_KEY', secretRef: 'sarvam-api-key' }
            { name: 'SARVAM_SPEECH_MODEL', value: sarvamSpeechModel }
            { name: 'SARVAM_TTS_MODEL', value: sarvamTtsModel }
            { name: 'SARVAM_TTS_SPEAKER', value: sarvamTtsSpeaker }
            { name: 'SARVAM_TTS_SPEAKERS', value: sarvamTtsSpeakers }
            { name: 'BACKOFFICE_WORKER', value: 'true' }
            { name: 'BACKOFFICE_TICK_SECONDS', value: '15' }
            { name: 'REASONING_PROVIDER', value: 'auto' }
            { name: 'SPEECH_PROVIDER', value: 'auto' }
            { name: 'INFERENCE_PROVIDER', value: 'auto' }
            { name: 'VOICE_PIPELINE', value: 'pipecat' }
            { name: 'MEMORY_BACKEND', value: 'supabase' }
            { name: 'DEMO_SHOP_SLUG', value: demoShopSlug }
            { name: 'SEED_DEMO', value: 'false' }
            { name: 'LOG_LEVEL', value: 'INFO' }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/api/health', port: 8000 }
              initialDelaySeconds: 30
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: { path: '/api/health', port: 8000 }
              initialDelaySeconds: 10
              periodSeconds: 10
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        // The back office worker ticks inside this process, so exactly one replica stays warm.
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
}

resource webApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'meghna-web'
  location: location
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 80
        transport: 'auto'
        allowInsecure: true
      }
      secrets: [
        {
          name: 'registry-password'
          value: acr.listCredentials().passwords[0].value
        }
      ]
      registries: [
        {
          server: '${acrName}.azurecr.io'
          username: acr.listCredentials().username
          passwordSecretRef: 'registry-password'
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'web'
          image: webImage
          resources: {
            cpu: json(webCpu)
            memory: webMemory
          }
          env: [
            // nginx renders this into proxy_pass and the voice websocket upgrade.
            // No port: Container Apps routes to the api's targetPort (8000) from the env's
            // internal ingress, which only listens on :80. Asking for :8000 opens a socket
            // that never answers, so every /api call hangs and nginx logs 499.
            { name: 'API_UPSTREAM', value: apiApp.properties.configuration.ingress.fqdn }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/', port: 80 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/', port: 80 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 2
      }
    }
  }
}

output registryLoginServer string = acr.properties.loginServer
output apiFqdn string = apiApp.properties.configuration.ingress.fqdn
output webUrl string = 'https://${webApp.properties.configuration.ingress.fqdn}'
