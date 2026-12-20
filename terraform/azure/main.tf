terraform {
  required_version = ">= 1.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.12"
    }
  }
}

# Configure Azure Provider
provider "azurerm" {
  features {
    key_vault {
      # Fully delete the vault on terraform destroy, so redeploying later starts clean
      purge_soft_delete_on_destroy = true
    }
  }
}

# Who is running Terraform (your az login), used to let you store secrets in the vault
data "azurerm_client_config" "current" {}

# Add a random acr_suffix to the acr name to make it globally unique.
resource "random_string" "acr_suffix" {
  length  = 6
  upper   = false
  lower   = true
  numeric = true
  special = false
}
locals {
  acr_basename = replace(var.project_name, "-", "") // only letters/numbers
  // keep base to <= 40 so base+6 <= 46 (under 50 char limit)
  acr_name = "${substr(local.acr_basename, 0, 40)}${random_string.acr_suffix.result}"
  // Key Vault names are globally unique, 3-24 characters
  key_vault_name = "kv-${substr(local.acr_basename, 0, 14)}-${random_string.acr_suffix.result}"
}

# Use existing resource group
data "azurerm_resource_group" "main" {
  name = var.resource_group_name
}

# Create Azure Container Registry
resource "azurerm_container_registry" "acr" {
  name                = local.acr_name
  resource_group_name = data.azurerm_resource_group.main.name
  location            = data.azurerm_resource_group.main.location
  sku                 = "Basic"
  # No admin user: you push with your own Azure login (az acr login),
  # and the Container App pulls with its managed identity
  admin_enabled = false

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

# Key Vault for the API keys.
# Terraform creates the vault and its access rules only. You store the actual key values
# with the az CLI (see the guide), so the keys never appear in Terraform's state file.
resource "azurerm_key_vault" "main" {
  name                       = local.key_vault_name
  location                   = data.azurerm_resource_group.main.location
  resource_group_name        = data.azurerm_resource_group.main.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  soft_delete_retention_days = 7
  purge_protection_enabled   = false

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

# Let you (the person running Terraform) store and manage the secrets
resource "azurerm_key_vault_access_policy" "deployer" {
  key_vault_id = azurerm_key_vault.main.id
  tenant_id    = data.azurerm_client_config.current.tenant_id
  object_id    = data.azurerm_client_config.current.object_id

  secret_permissions = ["Get", "List", "Set", "Delete", "Purge", "Recover"]
}

# An identity for the Container App, allowed only to read secrets
resource "azurerm_user_assigned_identity" "app" {
  name                = "${var.project_name}-identity"
  location            = data.azurerm_resource_group.main.location
  resource_group_name = data.azurerm_resource_group.main.name

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

resource "azurerm_key_vault_access_policy" "app" {
  key_vault_id = azurerm_key_vault.main.id
  tenant_id    = data.azurerm_client_config.current.tenant_id
  object_id    = azurerm_user_assigned_identity.app.principal_id

  secret_permissions = ["Get"]
}

# Let the app's identity pull images from the registry (no registry password needed)
resource "azurerm_role_assignment" "app_acr_pull" {
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

# New role assignments can take a minute to take effect across Azure.
# Wait before creating the Container App so its first image pull doesn't fail.
resource "time_sleep" "wait_for_acr_pull" {
  depends_on      = [azurerm_role_assignment.app_acr_pull]
  create_duration = "60s"
}

# Create Log Analytics Workspace for monitoring
resource "azurerm_log_analytics_workspace" "main" {
  name                = "${var.project_name}-logs"
  location            = data.azurerm_resource_group.main.location
  resource_group_name = data.azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

# Create Container App Environment
resource "azurerm_container_app_environment" "main" {
  name                       = "${var.project_name}-env"
  location                   = data.azurerm_resource_group.main.location
  resource_group_name        = data.azurerm_resource_group.main.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

# Create Container App
resource "azurerm_container_app" "main" {
  name                         = var.project_name
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = data.azurerm_resource_group.main.name
  revision_mode                = "Single"

  template {
    container {
      name = "main"
      # Built and pushed by you before terraform apply (see the guide)
      image  = "${azurerm_container_registry.acr.login_server}/${var.project_name}:${var.docker_image_tag}"
      cpu    = 1.0
      memory = "2.0Gi"

      # API keys come from the Container App secrets below, which read Key Vault
      env {
        name        = "OPENAI_API_KEY"
        secret_name = "openai-api-key"
      }

      env {
        name        = "SEMGREP_APP_TOKEN"
        secret_name = "semgrep-app-token"
      }

      env {
        name  = "ENVIRONMENT"
        value = "production"
      }


      env {
        name  = "PYTHONUNBUFFERED"
        value = "1"
      }
    }

    min_replicas = 0
    max_replicas = 1
  }

  ingress {
    external_enabled = true
    target_port      = 8000

    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.app.id
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }

  # References to Key Vault secrets (no values here); the app's identity reads them
  secret {
    name                = "openai-api-key"
    key_vault_secret_id = "${azurerm_key_vault.main.vault_uri}secrets/openai-api-key"
    identity            = azurerm_user_assigned_identity.app.id
  }

  secret {
    name                = "semgrep-app-token"
    key_vault_secret_id = "${azurerm_key_vault.main.vault_uri}secrets/semgrep-app-token"
    identity            = azurerm_user_assigned_identity.app.id
  }

  depends_on = [
    azurerm_key_vault_access_policy.app,
    time_sleep.wait_for_acr_pull
  ]

  tags = {
    environment = terraform.workspace
    project     = var.project_name
  }
}

# Outputs
output "app_url" {
  value       = "https://${azurerm_container_app.main.ingress[0].fqdn}"
  description = "URL of the deployed application"
}

output "acr_name" {
  value       = azurerm_container_registry.acr.name
  description = "Azure Container Registry name (for az acr login)"
}

output "acr_login_server" {
  value       = azurerm_container_registry.acr.login_server
  description = "Azure Container Registry login server"
}

output "key_vault_name" {
  value       = azurerm_key_vault.main.name
  description = "Key Vault holding the API keys"
}

output "resource_group" {
  value       = data.azurerm_resource_group.main.name
  description = "Resource group name"
}
