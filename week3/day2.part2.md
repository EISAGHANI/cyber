# Day 2 Part 2: Google Cloud Platform

This guide will deploy the Cybersecurity Analyzer to Google Cloud Run using Terraform. You'll build your Docker image, push it to Google Artifact Registry, and deploy it as a serverless container application.

## Prerequisites

✅ Complete the [GCP Setup Guide](./setup_gcp.md) first
✅ Terraform CLI installed (covered in previous course modules)
✅ Docker running locally
✅ `.env` file in project root with your API keys
✅ Note your GCP Project ID (e.g., `cyber-analyzer-123456`)

## Quick Terraform Check

If you missed the Terraform installation from previous modules:

```bash
# Check if Terraform is installed
terraform version

# If not installed:
# Mac: brew install terraform
# Windows: Download from https://terraform.io/downloads
# Linux: See https://terraform.io/docs/cli/install/apt.html
```

---

## Step 1: Get Your Project ID

You'll need your GCP Project ID (not the project name). Find it:

```bash
# List your projects and their IDs
gcloud projects list

# Should show something like:
# PROJECT_ID              NAME            PROJECT_NUMBER
# cyber-analyzer-123456   cyber-analyzer  123456789012
```

Copy your PROJECT_ID - you'll need it in the next steps.

---

## Step 2: Set Environment Variables

Load your API keys from your `.env` file and set your project details. Terraform reads the project ID and region from these variables. In Step 5 you'll store the API keys in Google Secret Manager, a secure secret store, so they're never written into your Terraform files or state:

### Mac/Linux:
```bash
# Load environment variables from .env file
export $(cat .env | xargs)

# Set your GCP Project ID (replace with your actual ID)
export TF_VAR_project_id="cyber-analyzer-123456"

# Set your region (us-central1 is the default used by Terraform)
export TF_VAR_region="us-central1"

# Verify they're loaded
echo "Project ID: $TF_VAR_project_id"
echo "Region: $TF_VAR_region"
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

# Set your GCP Project ID (replace with your actual ID)
$env:TF_VAR_project_id = "cyber-analyzer-123456"

# Set your region (us-central1 is the default used by Terraform)
$env:TF_VAR_region = "us-central1"

# Verify they're loaded
Write-Host "Project ID: $env:TF_VAR_project_id"
Write-Host "Region: $env:TF_VAR_region"
Write-Host "OpenAI key loaded: $($env:OPENAI_API_KEY.Substring(0,8))..."
Write-Host "Semgrep token loaded: $($env:SEMGREP_APP_TOKEN.Substring(0,8))..."
```

---

## Step 3: Initialize Terraform

Navigate to the GCP Terraform configuration:

```bash
cd terraform/gcp
```

Initialize Terraform and create a GCP workspace:

```bash
# Initialize Terraform
terraform init

# Create and select GCP workspace
terraform workspace new gcp
terraform workspace select gcp

# Verify you're in the right workspace
terraform workspace show
```

You should see output showing the Google provider being downloaded and the workspace set to `gcp`.

---

## Step 4: Authenticate with Google Cloud

Ensure you're authenticated and have the right project selected:

```bash
# Login to Google Cloud (will open browser)
gcloud auth login

# Set your project
gcloud config set project $TF_VAR_project_id

# Get application default credentials for Terraform
gcloud auth application-default login

# Align the quota project (prevents warning messages)
gcloud auth application-default set-quota-project $TF_VAR_project_id

# Configure Docker to push to Artifact Registry in your region
gcloud auth configure-docker us-central1-docker.pkg.dev

# Verify authentication
gcloud config list
```

Make sure the project shown matches your PROJECT_ID.

> **Note**: When running `gcloud auth configure-docker`, you'll be asked to update your Docker config. Type 'Y' to confirm. If you chose a different region in Step 2, use that region in place of `us-central1` (for example `europe-west1-docker.pkg.dev`).

---

## Step 5: Deploy to Cloud Run

Deployment happens in three parts:

1. **Create the Artifact Registry repository and the secrets**, then store your API keys in Secret Manager
2. **Build and push your Docker image** to the repository
3. **Deploy the Cloud Run service** that runs the image

The order matters: Cloud Run can only start once the image exists in the registry and the keys are in Secret Manager, and the image can only be pushed once the registry exists.

### Why Not Just Pass the Keys to Terraform?

If Terraform is given your API keys, it records them in plain text in its state file (`terraform.tfstate`). Anyone who sees that file can read your keys. Instead, Terraform creates two empty secrets in Google Secret Manager and tells Cloud Run *where* to find each key. You put the keys into the secrets yourself with `gcloud`, so Terraform never sees them. The Cloud Run service runs as its own service account that is only allowed to read these two secrets.

All commands in this step are run from the `terraform/gcp` directory.

### Step 5a: Create the Registry and Secrets, and Store Your API Keys

Use Terraform's `-target` option to create just the APIs, the registry and the (empty) secrets first:

On a Mac/Linux:

```bash
terraform apply \
  -target="google_project_service.artifactregistry" \
  -target="google_project_service.cloudrun" \
  -target="google_artifact_registry_repository.app" \
  -target="google_secret_manager_secret.openai_api_key" \
  -target="google_secret_manager_secret.semgrep_app_token"
```

On a PC:

```powershell
terraform apply -target="google_project_service.artifactregistry" -target="google_project_service.cloudrun" -target="google_artifact_registry_repository.app" -target="google_secret_manager_secret.openai_api_key" -target="google_secret_manager_secret.semgrep_app_token"
```

Type `yes` when prompted. Terraform will print a warning that "resource targeting is in effect": that's expected here, because we're deliberately creating only part of the infrastructure.

Now store your API keys in the two secrets. Each command adds a *version* (a value) to a secret.

On a Mac/Linux:

```bash
printf '%s' "$OPENAI_API_KEY" | gcloud secrets versions add openai-api-key --data-file=-
printf '%s' "$SEMGREP_APP_TOKEN" | gcloud secrets versions add semgrep-app-token --data-file=-
```

On a PC in PowerShell (this writes each key to a temporary file without a trailing newline, then deletes it):

```powershell
$f = Join-Path $env:TEMP "secret.txt"
Set-Content -Path $f -Value $env:OPENAI_API_KEY -NoNewline
gcloud secrets versions add openai-api-key --data-file=$f
Set-Content -Path $f -Value $env:SEMGREP_APP_TOKEN -NoNewline
gcloud secrets versions add semgrep-app-token --data-file=$f
Remove-Item $f
```

Confirm each secret now has a version:

```bash
gcloud secrets versions list openai-api-key
gcloud secrets versions list semgrep-app-token
```

Each should show version `1` with state `enabled`.

### Step 5b: Build and Push the Docker Image

First, set the full image name. It follows the pattern `REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE:TAG`:

On a Mac/Linux:

```bash
export IMAGE="${TF_VAR_region}-docker.pkg.dev/${TF_VAR_project_id}/cyber-analyzer/cyber-analyzer:latest"
echo $IMAGE
```

On a PC:

```powershell
$env:IMAGE = "$($env:TF_VAR_region)-docker.pkg.dev/$($env:TF_VAR_project_id)/cyber-analyzer/cyber-analyzer:latest"
Write-Host $env:IMAGE
```

Now build the image and push it. The `../..` points Docker at the project root, where the `Dockerfile` lives.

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

> **Why `--platform linux/amd64`?** Cloud Run runs on AMD64 (Intel/AMD) machines. On an Apple Silicon Mac, Docker builds ARM64 images by default, which won't run on Cloud Run. This flag makes the build work everywhere. It's a bit slower on Apple Silicon, but the image will run in the cloud.

The build takes a few minutes the first time. When the push finishes, you can confirm the image is in the registry:

```bash
gcloud artifacts docker images list us-central1-docker.pkg.dev/$TF_VAR_project_id/cyber-analyzer
```

(On a PC, replace `$TF_VAR_project_id` with `$env:TF_VAR_project_id`.)

### Step 5c: Deploy the Cloud Run Service

Now that the image is in place, deploy everything else. First, preview the plan:

```bash
terraform plan
```

Review the plan output. You should see:
- ✅ Enable Cloud Build and IAM APIs
- ✅ A service account for Cloud Run, with read access to the two secrets
- ✅ Cloud Run service deployment
- ✅ Public access IAM policy

(The registry, the secrets and the other APIs already exist from Step 5a, so they won't be created again.)

If everything looks good, apply the changes:

```bash
terraform apply
```

Type `yes` when prompted. This takes a few minutes as Cloud Run pulls your image, starts the service and configures public access.

**Important**: If you make code changes later, Terraform won't notice them by itself. It only sees the image *name*, not what's inside it. To deploy new code, build and push with a new tag and tell Terraform about it. See [Update the Application](#update-the-application) below.

---

## Step 6: Get Your Application URL

Once deployment completes, Terraform will output your application URL:

```bash
# Get the application URL
terraform output service_url
```

You should see something like:
```
"https://cyber-analyzer-abcdef123-uc.a.run.app"
```

🎉 **Your application is now live!** Visit the URL to test it.

> **Note for Google Workspace users**: If you get an error about organization policies blocking "allUsers", see [Google Workspace Restrictions](#google-workspace-restrictions) at the end of this guide.

---

## Step 7: Verify Deployment

### Test the Application
1. Open the URL from Step 6 in your browser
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

### Check Google Cloud Console
In the Cloud Console (https://console.cloud.google.com):
1. Select your project from the dropdown
2. Navigate to **Cloud Run** in the menu
3. You should see your `cyber-analyzer` service
4. Click on it to see metrics, logs, and configuration

### Monitor Logs
```bash
# View application logs
gcloud run services logs read cyber-analyzer \
  --limit=50 \
  --region=$TF_VAR_region

# Stream logs in real-time
gcloud alpha run services logs tail cyber-analyzer \
  --region=$TF_VAR_region
```

---

## Step 8: Clean Up Resources (Important!)

When you're done experimenting with GCP deployment, it's crucial to destroy all resources to avoid ongoing charges. Cloud Run has minimal idle costs, but Artifact Registry storage and any active traffic will incur charges.

### Destroy All GCP Resources

Run this command from the `terraform/gcp` directory:

```bash
terraform destroy
```

Terraform will show you what will be destroyed. Review the list and type `yes` when prompted.

This will remove:
- The Cloud Run service (cyber-analyzer)
- The Artifact Registry repository, including the Docker images you pushed to it
- The two Secret Manager secrets, including the API keys you stored in them
- The Cloud Run service account
- All associated IAM policies and configurations

### Verify Cleanup in Console

After destruction completes, verify everything is cleaned up:

1. **In Google Cloud Console** (https://console.cloud.google.com):
   - Navigate to **Cloud Run** in the menu
   - Your `cyber-analyzer` service should be gone
   - Navigate to **Artifact Registry** → **Repositories**
   - The `cyber-analyzer` repository should be gone

2. **Via CLI**:
```bash
# Check Cloud Run services (should be empty or not show cyber-analyzer)
gcloud run services list --region=us-central1

# Check Artifact Registry repositories (should not show cyber-analyzer)
gcloud artifacts repositories list --location=us-central1
```

3. **Double-check specific resources**:
```bash
# This should return an error saying the service doesn't exist
gcloud run services describe cyber-analyzer --region=us-central1
```

### Optional: Clean Up Remaining Registry Storage

If the `cyber-analyzer` repository is still listed (for example, if `terraform destroy` was interrupted), delete it and its images:

```bash
gcloud artifacts repositories delete cyber-analyzer --location=us-central1 --quiet
```

**💡 Pro Tip**: Always run `terraform destroy` at the end of each lab session. You can easily redeploy later with `terraform apply` when you need it again. Cloud Run charges are minimal when idle, but it's good practice to clean up learning resources.

---

## Understanding What Was Created

### Cost Breakdown (mostly free tier):
- **Cloud Run**: 2 million requests/month free, then ~$0.40 per million
- **Artifact Registry**: 0.5GB free storage, then ~$0.10/GB/month
- **Secret Manager**: 6 active secret versions and 10,000 reads/month free
- **Outbound Traffic**: 1GB/month free to North America
- **Total estimated cost**: < $1/month for learning

### Architecture:
```
Internet → Cloud Run Service → Your Docker Image
              ↓
     Artifact Registry
      (image storage)
```

### Resource Configuration:
- **CPU**: 1 vCPU (required for Semgrep processing)
- **Memory**: 2Gi (required for Semgrep rule registry loading)
- **Important**: Lower memory settings will cause Semgrep to fail with SIGKILL

### Scaling:
- **Min instances**: 0 (true scale to zero = $0 when idle)
- **Max instances**: 1 (keeps costs minimal)
- **Auto-scaling**: Based on concurrent requests
- **Cold start**: ~5-10 seconds on first request after idle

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
After making code changes, build and push the image with a **new tag** (`v2`, then `v3` next time, and so on), then tell Terraform to use that tag. The new tag is what makes Terraform roll out a new Cloud Run revision. Run these from `terraform/gcp`.

On a Mac/Linux:

```bash
export IMAGE="${TF_VAR_region}-docker.pkg.dev/${TF_VAR_project_id}/cyber-analyzer/cyber-analyzer:v2"
docker build --platform linux/amd64 -t $IMAGE ../..
docker push $IMAGE

terraform apply -var="docker_image_tag=v2"
```

On a PC:

```powershell
$env:IMAGE = "$($env:TF_VAR_region)-docker.pkg.dev/$($env:TF_VAR_project_id)/cyber-analyzer/cyber-analyzer:v2"
docker build --platform linux/amd64 -t $env:IMAGE ../..
docker push $env:IMAGE

terraform apply -var "docker_image_tag=v2"
```

> **Remember your tag**: From now on, pass the same `docker_image_tag` to every `terraform apply`. If you leave it out, Terraform goes back to the default `latest` tag and redeploys your original image.

### Change an API Key
To replace a key (for example, if you rotate your OpenAI key), add a new version to its secret with the same command as Step 5a. Cloud Run reads the `latest` version each time a new instance starts. Because the app scales to zero when idle, it will use the new key after about 15 minutes without traffic, or straight away the next time you deploy a new image tag. No Terraform changes are needed.

### View Service Details
```bash
# Get service information
gcloud run services describe cyber-analyzer \
  --region=$TF_VAR_region

# List all revisions
gcloud run revisions list \
  --service=cyber-analyzer \
  --region=$TF_VAR_region
```

### Clean Up (Important for Cost Management!)
When you're done with the lab:

```bash
# Destroy all resources
terraform destroy
```

Type `yes` to confirm. This removes everything and stops all charges.

This also deletes the Artifact Registry repository and the images in it.

---

## Troubleshooting

### "Failed to build Docker image"
- Make sure Docker is running: `docker ps`
- Ensure you're in the `terraform/gcp` directory, so that `../..` points at the project root
- Check Docker has enough disk space: `docker system df`

### Cloud Run fails with "Image ... not found"
- The image hasn't been pushed yet, or was pushed with a different tag. Complete Step 5b before Step 5c.
- Check what's in the registry: `gcloud artifacts docker images list us-central1-docker.pkg.dev/$TF_VAR_project_id/cyber-analyzer`
- Make sure the `docker_image_tag` you pass to Terraform matches the tag you pushed (`latest` if you didn't pass one)

### Cloud Run fails with "exec format error" or the container won't start
- The image was probably built for ARM64 (Apple Silicon default). Rebuild with `--platform linux/amd64`, push with a new tag, and redeploy.

### "Permission denied" or API errors
```bash
# Re-authenticate
gcloud auth application-default login

# Ensure APIs are enabled
gcloud services enable run.googleapis.com
gcloud services enable artifactregistry.googleapis.com
gcloud services enable cloudbuild.googleapis.com
```

### "Project not found"
- Verify project ID: `gcloud projects list`
- Ensure TF_VAR_project_id is set correctly
- Check you're in the right project: `gcloud config get-value project`

### "Environment variables not set"
- Re-run the environment variable commands from Step 2
- Check `.env` file exists and has correct format
- On Windows, ensure you're using PowerShell (not Command Prompt)

### Application returns 503 or doesn't load
- Cloud Run has cold starts - wait 10-15 seconds on first access
- Check logs: `gcloud run services logs read cyber-analyzer --limit=50`
- Verify the service is deployed: `gcloud run services list`

### "Secret ... not found" or "has no versions" when deploying
- The API keys must be stored in Secret Manager *before* Step 5c. Check: `gcloud secrets versions list openai-api-key`
- If a secret has no versions, run the key-storing commands from Step 5a, then `terraform apply` again

### "Permission denied on secret" when Cloud Run starts
- Terraform grants the Cloud Run service account access to the secrets just before creating the service. Google Cloud permissions can take a minute to take effect, so wait a minute and run `terraform apply` again

### Docker push failures
"Unauthenticated", "denied" or "permission" errors on `docker push` usually mean Docker isn't set up to log in to Artifact Registry:

```bash
# Configure Docker to use gcloud credentials for your region's registry
gcloud auth configure-docker us-central1-docker.pkg.dev

# Then retry the push (Mac/Linux shown; use $env:IMAGE on a PC)
docker push $IMAGE
```

If the error says the repository doesn't exist, run Step 5a first.

---

## Comparing Azure vs GCP

### Similarities:
- Both offer serverless container platforms
- Both scale to zero (though Cloud Run is faster)
- Both use similar Terraform patterns
- Both require 2GB RAM for Semgrep

### Key Differences:

| Feature | Azure Container Apps | Google Cloud Run |
|---------|---------------------|------------------|
| Cold Start | ~30 seconds | ~5-10 seconds |
| True Scale to Zero | Sort of (background processes) | Yes (completely stops) |
| Pricing Model | Per vCPU/Memory allocated | Per request + compute time |
| Container Registry | Azure Container Registry (ACR) | Artifact Registry |
| URL Format | Long subdomain | Shorter, cleaner |
| Free Tier | Limited | Generous (2M requests) |

### Which is Better?
- **For learning**: Cloud Run (better free tier)
- **For production**: Depends on your workload
- **For this course**: Both! Compare and learn

---

## Next Steps

🎉 **Congratulations!** You've successfully deployed to both Azure and GCP!

**What you've learned:**
- Google Cloud Run for serverless containers
- Building and pushing images to Google Artifact Registry
- Storing API keys in Secret Manager and granting least-privilege access with a service account
- Cross-platform cloud deployment patterns
- Terraform for multi-cloud infrastructure
- Cost optimization strategies

**Skills gained:**
- Multi-cloud deployment experience
- Infrastructure as Code with Terraform
- Container registry management
- Environment variable handling
- Cloud cost management

Keep both deployments for comparison, but remember to clean up when done to avoid charges!

---

## Google Workspace Restrictions

If you're using a Google Workspace account (custom domain email) instead of a personal Gmail account, you may encounter an error when Terraform tries to make your Cloud Run service publicly accessible:

```
Error: Error applying IAM policy for cloudrun service...
One or more users named in the policy do not belong to a permitted customer, 
perhaps due to an organization policy.
```

This happens because Google Workspace organizations often have domain-restricted sharing policies for security. Here's how to fix it:

### Option 1: Request Organization Policy Exception (Recommended)

If you have admin access to your Google Workspace:

1. **Check your current role**:
```bash
gcloud organizations list
gcloud organizations get-iam-policy YOUR_ORG_ID | grep -A5 "YOUR_EMAIL"
```

2. **Grant yourself Organization Policy Administrator** (if needed):
```bash
gcloud organizations add-iam-policy-binding YOUR_ORG_ID \
  --member="user:YOUR_EMAIL" \
  --role="roles/orgpolicy.policyAdmin"
```

3. **Modify the policy in GCP Console**:
   - Go to https://console.cloud.google.com
   - Switch from your organization to your specific project (top-left dropdown)
   - Navigate to **IAM & Admin** → **Organization Policies**
   - Find **"Domain restricted sharing"** (constraints/iam.allowedPolicyMemberDomains)
   - Click **"MANAGE POLICY"**
   - Add a rule with **"Allow All"** for your project
   - Save the changes

4. **Re-run Terraform**:
```bash
terraform apply
```

### Option 2: Contact Your Admin

If you don't have admin access:
1. Contact your Google Workspace administrator
2. Request an exception for your cyber-analyzer project
3. They need to allow "allUsers" for Cloud Run services in your project

### Option 3: Use Authenticated Access (Workaround)

If you can't modify the policy, you can still access your deployed service:

```bash
# This creates a local proxy to your Cloud Run service
gcloud run services proxy cyber-analyzer --region=us-central1
```

Then visit http://localhost:8080 in your browser.

### Why This Happens

- **Personal Gmail accounts**: No organization = no restrictions
- **Google Workspace accounts**: Organization policies enforce security by default
- **The fix**: Create a project-specific exception while keeping the organization secure

This is a one-time setup. Once configured, all future deployments to this project will work normally.