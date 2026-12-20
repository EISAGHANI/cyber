# Day 1 Part 2: Azure Deployment

This guide will deploy the Cybersecurity Analyzer to Azure Container Apps using Terraform. The deployment will store your API keys in Azure Key Vault, build your Docker image, push it to Azure Container Registry, and deploy it as a serverless container application.

## Prerequisites

✅ Complete Day 1 Part 1 first
✅ Terraform CLI installed (covered in previous course modules)
✅ Docker running locally
✅ `.env` file in project root with your API keys

## Quick Terraform Check

If you missed the Terraform installation from previous modules:

```bash
# Check if Terraform is installed
terraform version

# If not installed:
# Mac: brew install terraform
# Windows: Download from https://terraform.io/downloads
```

---

## Step 1: Set Environment Variables

Load your API keys from your `.env` file into your terminal session. In Step 4 you'll store them in Azure Key Vault, a secure secret store, so they're never written into your Terraform files or state:

### Mac/Linux:
```bash
# Load environment variables from .env file
export $(cat .env | xargs)

# Verify they're loaded
echo "OpenAI key loaded: ${OPENAI_API_KEY:0:8}..."
echo "Semgrep token loaded: ${SEMGREP_APP_TOKEN:0:8}..."
```

### Windows (PowerShell):
```powershell
# Load environment variables from .env file
Get-Content .env | ForEach-Object {
    $name, $value = $_.split('=', 2)
    Set-Item -Path "env:$name" -Value $value
}

# Verify they're loaded
Write-Host "OpenAI key loaded: $($env:OPENAI_API_KEY.Substring(0,8))..."
Write-Host "Semgrep token loaded: $($env:SEMGREP_APP_TOKEN.Substring(0,8))..."
```

---

## Step 2: Initialize Terraform

Navigate to the Azure Terraform configuration:

```bash
cd terraform/azure
```

Initialize Terraform and create an Azure workspace:

```bash
# Initialize Terraform
terraform init

# Create and select Azure workspace
terraform workspace new azure
terraform workspace select azure

# Verify you're in the right workspace
terraform workspace show
```

You should see output showing the Azure provider being downloaded and the workspace set to `azure`.

---

## Step 3: Login to Azure and Register Providers

Ensure you're logged into Azure CLI and register the required resource providers:

```bash
# Login to Azure (will open browser)
az login

# Verify you're logged in and see your subscription
az account show --output table
```

Make sure the subscription shown matches what you set up in the Azure setup guide.

### Understanding Resource Providers

In Azure, resource providers are services that supply Azure resources. Think of them as Azure's way of organizing and enabling different cloud services. This is somewhat similar to enabling AWS services or APIs, but with a key difference: in AWS, most services are automatically available once you have the right IAM permissions. In Azure, you need to explicitly register resource providers before you can create resources of that type in your subscription. It's a one-time setup that tells Azure "I want to be able to use Container Apps, Log Analytics, Key Vault and managed identities in this subscription." This registration is free and just enables the capability - you only pay when you actually create resources.

Now register the required Azure resource providers (one-time setup):

```bash
# Register Container Apps provider
az provider register --namespace Microsoft.App

# Register Log Analytics provider
az provider register --namespace Microsoft.OperationalInsights

# Register Key Vault and managed identity providers (for storing API keys securely)
az provider register --namespace Microsoft.KeyVault
az provider register --namespace Microsoft.ManagedIdentity

# Check registration status (should show "Registered")
az provider show --namespace Microsoft.App --query "registrationState" -o tsv
az provider show --namespace Microsoft.OperationalInsights --query "registrationState" -o tsv
az provider show --namespace Microsoft.KeyVault --query "registrationState" -o tsv
az provider show --namespace Microsoft.ManagedIdentity --query "registrationState" -o tsv
```

⏳ **Wait for registration**: If any shows "Registering", wait 1-2 minutes and check again. All four must show "Registered" before proceeding.

---

## Step 4: Deploy to Azure

Deployment happens in four parts:

1. **Create the Key Vault and the Container Registry**: Azure's secure store for secrets like API keys, and the place your Docker image will live
2. **Store your API keys in the Key Vault**
3. **Build and push your Docker image** to the registry
4. **Deploy everything else**: the Container App and what it needs to run

The order matters: the Container App can only start once the image is in the registry and the keys are in the vault.

### Why Not Just Pass the Keys to Terraform?

If Terraform is given your API keys, it records them in plain text in its state file (`terraform.tfstate`). Anyone who sees that file can read your keys. Instead, Terraform creates an empty Key Vault and tells the Container App *where* to find each key. You put the keys into the vault yourself with the Azure CLI, so Terraform never sees them. The Container App gets its own identity (a *managed identity*) that is only allowed to read secrets from this vault.

The same idea applies to the registry: there's no registry password at all. You push images using your own Azure login, and the Container App pulls them using its managed identity, which is only allowed to pull (the `AcrPull` role).

All commands in this step are run from the `terraform/azure` directory.

### Step 4a: Create the Key Vault and Container Registry

Use Terraform's `-target` option to create just the Key Vault (plus the access rule that lets you store secrets in it) and the Container Registry:

```bash
terraform apply -target="azurerm_key_vault_access_policy.deployer" -target="azurerm_container_registry.acr"
```

Type `yes` when prompted. Terraform will print a warning that "resource targeting is in effect": that's expected here, because we're deliberately creating only part of the infrastructure.

### Step 4b: Store Your API Keys

Look up the Key Vault's name (it ends in a random suffix to make it globally unique), then store both keys in it.

On a Mac/Linux:

```bash
export KEY_VAULT=$(az keyvault list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv)
echo "Key Vault: $KEY_VAULT"

az keyvault secret set --vault-name $KEY_VAULT --name openai-api-key --value "$OPENAI_API_KEY" --output none
az keyvault secret set --vault-name $KEY_VAULT --name semgrep-app-token --value "$SEMGREP_APP_TOKEN" --output none
```

On a PC in PowerShell:

```powershell
$env:KEY_VAULT = az keyvault list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv
Write-Host "Key Vault: $env:KEY_VAULT"

az keyvault secret set --vault-name $env:KEY_VAULT --name openai-api-key --value $env:OPENAI_API_KEY --output none
az keyvault secret set --vault-name $env:KEY_VAULT --name semgrep-app-token --value $env:SEMGREP_APP_TOKEN --output none
```

Confirm both secrets are there (this lists their names, not their values):

```bash
az keyvault secret list --vault-name $KEY_VAULT --query "[].name" -o tsv
```

(On a PC, use `$env:KEY_VAULT` in place of `$KEY_VAULT`.) You should see `openai-api-key` and `semgrep-app-token`.

### Step 4c: Build and Push the Docker Image

Log Docker in to your registry using your Azure login, and set the full image name. It follows the pattern `REGISTRY.azurecr.io/IMAGE:TAG`:

On a Mac/Linux:

```bash
export ACR_NAME=$(az acr list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv)
az acr login --name $ACR_NAME

export IMAGE="$ACR_NAME.azurecr.io/cyber-analyzer:latest"
echo $IMAGE
```

On a PC in PowerShell:

```powershell
$env:ACR_NAME = az acr list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv
az acr login --name $env:ACR_NAME

$env:IMAGE = "$($env:ACR_NAME).azurecr.io/cyber-analyzer:latest"
Write-Host $env:IMAGE
```

You should see `Login Succeeded`. Now build the image and push it. The `../..` points Docker at the project root, where the `Dockerfile` lives.

On a Mac/Linux:

```bash
docker build --platform linux/amd64 -t $IMAGE ../..
docker push $IMAGE
```

On a PC:

```powershell
docker build --platform linux/amd64 -t $env:IMAGE ../..
docker push $env:IMAGE
```

> **Why `--platform linux/amd64`?** Azure Container Apps runs on AMD64 (Intel/AMD) machines. On an Apple Silicon Mac, Docker builds ARM64 images by default, which won't run on Azure. This flag makes the build work everywhere. It's a bit slower on Apple Silicon, but the image will run in the cloud.

The build takes a few minutes the first time. When the push finishes, confirm the image is in the registry:

```bash
az acr repository show-tags --name $ACR_NAME --repository cyber-analyzer -o table
```

(On a PC, use `$env:ACR_NAME`.) You should see the `latest` tag.

### Step 4d: Deploy Everything Else

Preview the plan:

```bash
terraform plan
```

Review the plan output. You should see:
- ✅ Log Analytics Workspace
- ✅ Container App Environment
- ✅ Managed identity for the app, with read access to the Key Vault and pull access to the registry
- ✅ Container App

If everything looks good, apply the changes:

```bash
terraform apply
```

Type `yes` when prompted. This takes a few minutes as it:
1. Creates the Container App infrastructure and the app's identity
2. Gives the identity access to the Key Vault and the registry (then waits a minute for Azure to apply the access)
3. Deploys your application, which pulls your image and reads its API keys from the Key Vault

**Important**: If you make code changes later, Terraform won't notice them by itself. It only sees the image *name*, not what's inside it. To deploy new code, build and push with a new tag and tell Terraform about it. See [Update the Application](#update-the-application) below.

---

## Step 5: Get Your Application URL

Once deployment completes, Terraform will output your application URL:

```bash
# Get the application URL
terraform output app_url
```

You should see something like:
```
"https://cyber-analyzer.nicehill-12345678.eastus.azurecontainerapps.io"
```

🎉 **Your application is now live!** Visit the URL to test it.

---

## Step 6: Verify Deployment

### Test the Application
1. Open the URL from Step 5 in your browser
2. You should see the Cybersecurity Analyzer interface
3. Try uploading a Python file to verify it works end-to-end

### Built-in Usage Limits

Your app now has a public URL, and every analysis is a paid OpenAI call, so anyone who finds the URL could spend your credits. To make that harder, the backend applies these limits (see `backend/limits.py`):

| Limit | Default | What visitors see when it's reached |
|-------|---------|-------------------------------------|
| Code size per analysis | 20,000 characters | "Code is too long…" |
| Analyses per visitor (IP address) | 10 per hour | "Rate limit reached…" |
| Analyses in total | 200 per day | "…reached its analysis limit for today…" |
| Analyses running at once | 2 | "The analyzer is busy…" |

The counters are kept in memory, so they reset whenever the container restarts or scales to zero. They're a first line of defence, not a guarantee, which is why the OpenAI spending limit from Day 1 Part 0 matters. If you haven't set one yet, do it now.

### Check Azure Resources
In the Azure Portal (https://portal.azure.com):
1. Navigate to your resource group: `cyber-analyzer-rg`
2. You should see:
   - Container registry (cyberanalyzeracr)
   - Log Analytics workspace (cyber-analyzer-logs)
   - Container App Environment (cyber-analyzer-env)
   - Container App (cyber-analyzer)

### Monitor Logs
```bash
# View application logs
az containerapp logs show --name cyber-analyzer --resource-group cyber-analyzer-rg --follow
```

### Check Costs Incurred
It's good practice to check your costs regularly. In the Azure Portal:
1. Search for **"Cost Management"** in the top search bar
2. Click **"Cost analysis"** in the left menu
3. Set the scope to your subscription
4. Look at **"Accumulated costs"** for the current billing period
5. Filter by resource group `cyber-analyzer-rg` to see costs for this project

For the command line:
```bash
# Check current usage (may take a few hours to update)
az consumption usage list \
  --start-date $(date -u -d '7 days ago' '+%Y-%m-%d') \
  --end-date $(date -u '+%Y-%m-%d') \
  --query "[?contains(instanceId, 'cyber-analyzer')].{Resource:instanceName, Cost:pretaxCost, Currency:currency}" \
  --output table
```

**Note**: Azure costs can take 24-48 hours to appear. Container Apps charges are minimal when idle but check regularly to avoid surprises.

---

## Step 7: Clean Up Resources (Important!)

When you're done experimenting with Azure deployment, it's crucial to destroy all resources to avoid ongoing charges. Container Apps can generate costs even when idle, so always clean up after your learning sessions.

### Destroy All Azure Resources

Run this command from the `terraform/azure` directory:

```bash
# Destroy all resources created by Terraform
terraform destroy
```

Terraform will show you what will be destroyed. Review the list and type `yes` when prompted.

This will remove:
- The Container App (cyber-analyzer)
- The Container App Environment  
- The Container Registry and all images
- The Log Analytics workspace
- The Key Vault, including the API keys you stored in it
- The app's managed identity
- All associated configurations

### Verify Cleanup

After destruction completes:

1. **In Azure Portal**: 
   - Go to your resource group `cyber-analyzer-rg`
   - It should be empty or show "No resources to display"

2. **Via CLI**:
```bash
# List resources in the resource group (should be empty)
az resource list --resource-group cyber-analyzer-rg --output table
```

3. **Double-check Container Registry**:
```bash
# Should print an empty list
az acr list --resource-group cyber-analyzer-rg --output table
```

### Keep the Resource Group

You can keep the empty resource group for future deployments - it costs nothing. If you want to remove it too:

```bash
# Optional: Delete the resource group entirely
az group delete --name cyber-analyzer-rg --yes
```

**💡 Pro Tip**: Always run `terraform destroy` at the end of each lab session. You can easily redeploy later with `terraform apply` when you need it again.

---

## Understanding What Was Created

### Cost Breakdown (all very low cost/free):
- **Container Registry**: Basic tier (~$5/month, includes 10GB storage)
- **Container App**: Pay-per-use, scales to zero (~$0 when not in use)
- **Log Analytics**: 5GB free per month
- **Key Vault**: Standard tier, ~$0.03 per 10,000 secret reads (effectively free here)
- **Total estimated cost**: < $5/month for learning

### Architecture:
```
Internet → Container App → Your Docker Image
              ↓
          Log Analytics (monitoring)
              ↓
      Container Registry (image storage)
```

### Resource Configuration:
- **CPU**: 1.0 vCPU (required for Semgrep processing)
- **Memory**: 2.0Gi (required for Semgrep rule registry loading)
- **Important**: Lower memory settings will cause Semgrep to fail with SIGKILL

### Scaling:
- **Min replicas**: 0 (scales to zero when not used = $0)
- **Max replicas**: 1 (keeps costs minimal)
- **Auto-scaling**: Based on HTTP requests

---

## Managing Your Deployment

### View Infrastructure State
```bash
# See what's deployed
terraform show

# List all resources
terraform state list
```

### Update the Application
After making code changes, build and push the image with a **new tag** (`v2`, then `v3` next time, and so on), then tell Terraform to use that tag. The new tag is what makes Terraform roll out a new revision. Run these from `terraform/azure`.

On a Mac/Linux:

```bash
export ACR_NAME=$(az acr list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv)
az acr login --name $ACR_NAME
export IMAGE="$ACR_NAME.azurecr.io/cyber-analyzer:v2"
docker build --platform linux/amd64 -t $IMAGE ../..
docker push $IMAGE

terraform apply -var="docker_image_tag=v2"
```

On a PC:

```powershell
$env:ACR_NAME = az acr list --resource-group cyber-analyzer-rg --query "[0].name" -o tsv
az acr login --name $env:ACR_NAME
$env:IMAGE = "$($env:ACR_NAME).azurecr.io/cyber-analyzer:v2"
docker build --platform linux/amd64 -t $env:IMAGE ../..
docker push $env:IMAGE

terraform apply -var "docker_image_tag=v2"
```

> **Remember your tag**: From now on, pass the same `docker_image_tag` to every `terraform apply`. If you leave it out, Terraform goes back to the default `latest` tag and redeploys your original image.

### Change an API Key
To replace a key (for example, if you rotate your OpenAI key), store the new value in the Key Vault with the same command as Step 4b; it becomes the new version of the secret. The Container App picks up new secret versions automatically, which can take up to 30 minutes. To use it straight away, restart the app's current revision:

```bash
az containerapp revision restart --name cyber-analyzer --resource-group cyber-analyzer-rg \
  --revision $(az containerapp show --name cyber-analyzer --resource-group cyber-analyzer-rg --query properties.latestRevisionName -o tsv)
```

(On a PC, put the command on one line.) No Terraform changes are needed.

### Clean Up (Important for Cost Management!)
When you're done with the lab:

```bash
# Destroy all resources
terraform destroy
```

Type `yes` to confirm. This removes everything and stops all charges.

---

## Troubleshooting

### "Failed to build Docker image"
- Make sure Docker is running: `docker ps`
- Ensure you're in the `terraform/azure` directory, so that `../..` points at the project root
- Check Docker has enough disk space: `docker system df`

### "unauthorized" or "authentication required" on `docker push`
- Docker's registry login expires after about 3 hours. Run `az acr login --name $ACR_NAME` again (on a PC, `$env:ACR_NAME`)
- If it still fails, run `az login` again, then `az acr login`

### Container App fails with "image not found" or "unauthorized" pulling the image
- The image must be pushed before Step 4d, and the tag must match: check with `az acr repository show-tags --name $ACR_NAME --repository cyber-analyzer -o table`
- Azure can take a few minutes to apply new access. Wait two minutes and run `terraform apply` again

### "AuthorizationFailed" creating the role assignment
- Giving the app's identity pull access needs permission to assign roles in your subscription. With Azure for Students you're the subscription Owner, so this should work; if you're using an organization's subscription, ask its administrator for the Owner or User Access Administrator role on the `cyber-analyzer-rg` resource group

### "MissingSubscriptionRegistration" error
This means Azure resource providers aren't registered:
```bash
# Register the required providers
az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
az provider register --namespace Microsoft.KeyVault
az provider register --namespace Microsoft.ManagedIdentity

# Wait for registration to complete
az provider show --namespace Microsoft.App --query "registrationState" -o tsv
```
Re-run `terraform apply` once all of them show "Registered".

### "Forbidden" or "does not have secrets set permission" when storing keys (Step 4b)
- Make sure Step 4a finished successfully: it creates the access rule that lets you store secrets
- Make sure you're logged in as the same account that ran Terraform: `az account show`
- Re-run Step 4a, then try Step 4b again

### Container App fails to start, or errors mention Key Vault secrets
- The keys must be in the Key Vault *before* Step 4d. Check: `az keyvault secret list --vault-name $KEY_VAULT --query "[].name" -o tsv`
- If a secret is missing, store it (Step 4b) and run `terraform apply` again

### "Vault name already exists" or "soft-deleted vault" errors
Deleted Key Vaults are kept for a few days. Terraform purges the vault on `terraform destroy`, but if a destroy was interrupted, purge it yourself and try again:
```bash
az keyvault list-deleted --query "[].name" -o tsv
az keyvault purge --name <vault-name-from-the-list>
```

### "Login server could not be found"
- Run `az login` again
- Verify resource group exists: `az group show --name cyber-analyzer-rg`
- Make sure Step 4a finished: `az acr list --resource-group cyber-analyzer-rg -o table` should show one registry

### "Environment variables not set"
- Re-run the environment variable commands from Step 1
- Check `.env` file exists and has correct format

### "Terraform workspace issues"
```bash
# List workspaces
terraform workspace list

# Switch back to azure
terraform workspace select azure
```

### Application not accessible
- Check the URL from `terraform output app_url`
- Wait 2-3 minutes after deployment completes
- Check logs: `az containerapp logs show --name cyber-analyzer --resource-group cyber-analyzer-rg`

---

## Next Steps

🎉 **Congratulations!** You've successfully deployed a containerized application to Azure using Infrastructure as Code.

**What you've learned:**
- Azure Container Apps for serverless containers
- Azure Container Registry for image storage
- Terraform workspaces for environment management
- Storing API keys in Azure Key Vault and reading them with a managed identity
- Cost-effective cloud architecture patterns

**Coming up next:** We'll deploy the same application to Google Cloud Platform using Cloud Run and compare the two approaches!