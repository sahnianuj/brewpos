# BrewPOS Act 2 on Confluent Cloud: the whole stack, from the environment and Kafka cluster down to the connector.
#
#   make confluent-deploy    from nothing: this stack, the Flink statements, Tableflow, and the new keys into .env
#   make confluent-destroy  deletes everything in the Confluent org (cluster, manual leftovers) except the Cloud key
#   make confluent-check     lists environments and clusters (proves the Cloud API key works)
#   make confluent-plan      shows what this stack would change
#   make confluent-up        applies it and writes the new keys into .env
#   make confluent-down      destroys everything here except the environment and cluster (story 9's demo-down)
#
# Auth: the provider reads CONFLUENT_CLOUD_API_KEY / CONFLUENT_CLOUD_API_SECRET (a "Cloud resource management" key)
# from the environment; scripts/confluent.py passes them in from .env.
# State is local and git-ignored. It holds the API secrets this stack creates, so never commit or share it.

terraform {
  required_version = ">= 1.10.0"
  required_providers {
    confluent = {
      source  = "confluentinc/confluent"
      version = "~> 2.0"
    }
  }
}

provider "confluent" {}

variable "owner_user_id" {
  type        = string
  description = "u-..., your Confluent user: the owner of the Cloud API key in .env (scripts/confluent.py looks it up)"
}

variable "environment_name" {
  type    = string
  default = "brewpos" # also the Flink catalog name
}

variable "cluster_name" {
  type    = string
  default = "brewPOS-demo" # also the Flink database name
}

# Story 2: the Capella side of the Couchbase source connector. Leave the password blank and the connector isn't created,
# so `make confluent-up` works before the Capella database user exists. scripts/confluent.py fills these from .env
# (CB_CONN_STRING, CB_CONNECTOR_USERNAME, CB_CONNECTOR_PASSWORD).
variable "couchbase_seed_nodes" {
  type    = string
  default = ""
}

variable "couchbase_username" {
  type    = string
  default = ""
}

variable "couchbase_password" {
  type      = string
  default   = ""
  sensitive = true
}

# Story 6: Tableflow can only be enabled on `orders` once Flink has created that topic. `make confluent-deploy` applies
# with this off first, starts the Flink statements, then applies again with it on.
variable "enable_tableflow" {
  type    = bool
  default = true
}

variable "flink_max_cfu" {
  type    = number
  default = 5 # the smallest pool; billed only while statements run
}

# ---------------------------------------------------------------------------------------- environment and cluster
# AWS us-east-2, the same cloud and region as Capella, so the connector's traffic stays local. Standard is the cheapest
# type with connectors, Tableflow and topic-level RBAC. It bills by the hour from creation, even when idle.
resource "confluent_environment" "env" {
  display_name = var.environment_name
  stream_governance {
    package = "ESSENTIALS"
  }
}

resource "confluent_kafka_cluster" "main" {
  display_name = var.cluster_name
  availability = "SINGLE_ZONE"
  cloud        = "AWS"
  region       = "us-east-2"
  standard {}
  environment {
    id = confluent_environment.env.id
  }
}

# Schema Registry comes with the environment, placed in the region of its first cluster, so it is read after the cluster.
data "confluent_schema_registry_cluster" "sr" {
  environment {
    id = confluent_environment.env.id
  }
  depends_on = [confluent_kafka_cluster.main]
}

# ---------------------------------------------------------------------------------------------------------------- flink
data "confluent_organization" "org" {}

data "confluent_flink_region" "region" {
  cloud  = confluent_kafka_cluster.main.cloud
  region = confluent_kafka_cluster.main.region
}

resource "confluent_flink_compute_pool" "pool" {
  display_name = "brewpos-pool"
  cloud        = confluent_kafka_cluster.main.cloud
  region       = confluent_kafka_cluster.main.region
  max_cfu      = var.flink_max_cfu
  environment {
    id = confluent_environment.env.id
  }
}

# ------------------------------------------------------------------------------------------------------ service accounts
resource "confluent_service_account" "sa" {
  for_each = {
    connector   = "BrewPOS: Couchbase source connector, writes orders.raw"
    flink       = "BrewPOS: Flink statements, orders.raw to the derived topics"
    "hq-bridge" = "BrewPOS: HQ bridge, read-only consumer"
    observer    = "BrewPOS: read-only on every BrewPOS topic, for make confluent-tail and measurements"
  }
  display_name = "brewpos-${each.key}"
  description  = each.value
}

# --------------------------------------------------------------------------------------------- least-privilege access
locals {
  kafka_crn     = "${confluent_kafka_cluster.main.rbac_crn}/kafka=${confluent_kafka_cluster.main.id}"
  sr_crn        = data.confluent_schema_registry_cluster.sr.resource_name
  flink_outputs = ["orders", "orders.dlq", "sales_per_store_minute", "store_alerts", "store_activity", "sales_per_store_minute_window"]
  hq_topics     = ["orders", "sales_per_store_minute", "store_alerts"]

  # `on` names what a binding covers without IDs: kafka/<resource>, sr/<subject> or environment. Terraform keys the
  # bindings by it, so it can plan them before the cluster exists; the full CRN is built in the resource below.
  bindings = concat(
    # Connector: create and write orders.raw only.
    [
      { sa = "connector", role = "DeveloperManage", on = "kafka/topic=orders.raw" },
      { sa = "connector", role = "DeveloperWrite", on = "kafka/topic=orders.raw" },
      { sa = "connector", role = "DeveloperWrite", on = "sr/subject=orders.raw-value" },
    ],
    # Flink: run statements, read orders.raw, own the four derived topics and their schemas.
    [
      { sa = "flink", role = "FlinkDeveloper", on = "environment" },
      { sa = "flink", role = "DeveloperRead", on = "kafka/topic=orders.raw" },
      { sa = "flink", role = "DeveloperRead", on = "sr/subject=orders.raw-value" },
      { sa = "flink", role = "DeveloperRead", on = "sr/subject=orders.raw-key" },
      # Flink writes with Kafka transactions; its transactional IDs start with _confluent-flink_.
      { sa = "flink", role = "DeveloperWrite", on = "kafka/transactional-id=_confluent-flink_*" },
    ],
    flatten([for t in local.flink_outputs : concat(
      [for r in ["DeveloperManage", "DeveloperRead", "DeveloperWrite"] :
      { sa = "flink", role = r, on = "kafka/topic=${t}" }],
      # ResourceOwner on its own output subjects lets DROP TABLE delete the table's schemas with its topic
      # (DeveloperManage isn't enough: Schema Registry answered 40301 "denied operation Delete").
      flatten([for s in ["key", "value"] : [for r in ["DeveloperRead", "DeveloperWrite", "ResourceOwner"] :
      { sa = "flink", role = r, on = "sr/subject=${t}-${s}" }]]),
    )]),
    # Observer: read every BrewPOS topic (for watching and measuring), its own consumer groups. Never writes.
    [{ sa = "observer", role = "DeveloperRead", on = "kafka/group=brewpos-observer*" }],
    [for t in concat(["orders.raw"], local.flink_outputs) :
    { sa = "observer", role = "DeveloperRead", on = "kafka/topic=${t}" }],
    # HQ bridge: read three topics, their schemas and its own consumer groups (hq-bridge*). Nothing else.
    [{ sa = "hq-bridge", role = "DeveloperRead", on = "kafka/group=hq-bridge*" }],
    flatten([for t in local.hq_topics : concat(
      [{ sa = "hq-bridge", role = "DeveloperRead", on = "kafka/topic=${t}" }],
      [for s in ["key", "value"] :
      { sa = "hq-bridge", role = "DeveloperRead", on = "sr/subject=${t}-${s}" }],
    )]),
  )
}

resource "confluent_role_binding" "rb" {
  for_each  = { for b in local.bindings : "${b.sa} ${b.role} ${b.on}" => b }
  principal = "User:${confluent_service_account.sa[each.value.sa].id}"
  role_name = each.value.role
  crn_pattern = (each.value.on == "environment" ? confluent_environment.env.resource_name
    : startswith(each.value.on, "kafka/") ? "${local.kafka_crn}/${trimprefix(each.value.on, "kafka/")}"
  : "${local.sr_crn}/${trimprefix(each.value.on, "sr/")}")
}

# ------------------------------------------------------------------------------------------------------------ api keys
# Flink needs no key: statements run as brewpos-flink through the Confluent UI or CLI login.
resource "confluent_api_key" "kafka" {
  for_each     = toset(["connector", "hq-bridge", "observer"])
  display_name = "brewpos-${each.key}-kafka"
  description  = "Kafka key for brewpos-${each.key} (Terraform, infra/confluent)"
  owner {
    id          = confluent_service_account.sa[each.key].id
    api_version = confluent_service_account.sa[each.key].api_version
    kind        = confluent_service_account.sa[each.key].kind
  }
  managed_resource {
    id          = confluent_kafka_cluster.main.id
    api_version = confluent_kafka_cluster.main.api_version
    kind        = confluent_kafka_cluster.main.kind
    environment {
      id = confluent_environment.env.id
    }
  }
}

# Flink key: scripts/flink.py submits statements with it (through the region's REST endpoint); they run as brewpos-flink.
resource "confluent_api_key" "flink" {
  display_name = "brewpos-flink-region"
  description  = "Flink key for brewpos-flink (Terraform, infra/confluent)"
  owner {
    id          = confluent_service_account.sa["flink"].id
    api_version = confluent_service_account.sa["flink"].api_version
    kind        = confluent_service_account.sa["flink"].kind
  }
  managed_resource {
    id          = data.confluent_flink_region.region.id
    api_version = data.confluent_flink_region.region.api_version
    kind        = data.confluent_flink_region.region.kind
    environment {
      id = confluent_environment.env.id
    }
  }
}

resource "confluent_api_key" "sr_hq" {
  display_name = "brewpos-hq-bridge-schema-registry"
  description  = "Schema Registry key for brewpos-hq-bridge (Terraform, infra/confluent)"
  owner {
    id          = confluent_service_account.sa["hq-bridge"].id
    api_version = confluent_service_account.sa["hq-bridge"].api_version
    kind        = confluent_service_account.sa["hq-bridge"].kind
  }
  managed_resource {
    id          = data.confluent_schema_registry_cluster.sr.id
    api_version = data.confluent_schema_registry_cluster.sr.api_version
    kind        = data.confluent_schema_registry_cluster.sr.kind
    environment {
      id = confluent_environment.env.id
    }
  }
}

# --------------------------------------------------------------------------------------------------------------- topic
# Created with the connector's own key, which proves that key and its role bindings work. Role bindings can take a
# minute to take effect: if the first apply fails here with 403, run `make confluent-up` again.
resource "confluent_kafka_topic" "orders_raw" {
  kafka_cluster {
    id = confluent_kafka_cluster.main.id
  }
  topic_name       = "orders.raw"
  partitions_count = 6 # keyed by store_id
  rest_endpoint    = confluent_kafka_cluster.main.rest_endpoint
  credentials {
    key    = confluent_api_key.kafka["connector"].id
    secret = confluent_api_key.kafka["connector"].secret
  }
  depends_on = [confluent_role_binding.rb]
}

# ----------------------------------------------------------------------------------------------- story 6: tableflow
# Tableflow keeps `orders` as an Iceberg table in Confluent-managed storage; finance reads it through Tableflow's
# Iceberg REST catalog (scripts/finance_query.py, DuckDB) with this read key, owned by brewpos-flink.
resource "confluent_api_key" "tableflow" {
  display_name = "brewpos-tableflow"
  description  = "Tableflow key for brewpos-flink: reads the orders Iceberg table through the REST catalog"
  owner {
    id          = confluent_service_account.sa["flink"].id
    api_version = confluent_service_account.sa["flink"].api_version
    kind        = confluent_service_account.sa["flink"].kind
  }
  managed_resource {
    id          = "tableflow"
    api_version = "tableflow/v1"
    kind        = "Tableflow"
  }
}

# Enabling Tableflow on a topic is an admin action (a service account's key got 403 even as ResourceOwner of the
# topic), so it uses a Tableflow key owned by your user, created here and deleted with the stack.
resource "confluent_api_key" "tableflow_admin" {
  display_name = "brewpos-tableflow-admin"
  description  = "Tableflow key owned by your user: enables Tableflow on orders (Terraform, infra/confluent)"
  owner {
    id          = var.owner_user_id
    api_version = "iam/v2"
    kind        = "User"
  }
  managed_resource {
    id          = "tableflow"
    api_version = "tableflow/v1"
    kind        = "Tableflow"
  }
}

resource "confluent_tableflow_topic" "orders" {
  count = var.enable_tableflow ? 1 : 0
  environment {
    id = confluent_environment.env.id
  }
  kafka_cluster {
    id = confluent_kafka_cluster.main.id
  }
  display_name  = "orders"
  table_formats = ["ICEBERG"]
  managed_storage {}
  credentials {
    key    = confluent_api_key.tableflow_admin.id
    secret = confluent_api_key.tableflow_admin.secret
  }
}

# ------------------------------------------------------------------------------------------------- story 2: connector
# Confluent's public egress IPs for fully managed connectors in this cloud and region. Capella's IP allowlist must
# contain these so the connector can reach it over the internet (`make confluent-up` prints them).
data "confluent_ip_addresses" "connect_egress" {
  filter {
    clouds        = [confluent_kafka_cluster.main.cloud]
    regions       = [confluent_kafka_cluster.main.region]
    services      = ["CONNECT"]
    address_types = ["EGRESS"]
  }
}

# The fully managed Couchbase Source connector: streams brew.pos.orders from Capella into orders.raw over DCP.
# The value is the order document's raw JSON, the key its document ID. It runs as brewpos-connector (its Kafka key), and
# it starts from now (SAVED_OFFSET_OR_NOW): no history backfill. After a restart it resumes from its saved offset.
resource "confluent_connector" "couchbase_source" {
  count = var.couchbase_password == "" ? 0 : 1

  environment {
    id = confluent_environment.env.id
  }
  kafka_cluster {
    id = confluent_kafka_cluster.main.id
  }

  # kafka.api.key sits here too: Confluent doesn't echo it back, so in config_nonsensitive it showed as drift every plan.
  config_sensitive = {
    "kafka.api.key"      = confluent_api_key.kafka["connector"].id
    "kafka.api.secret"   = confluent_api_key.kafka["connector"].secret
    "couchbase.password" = var.couchbase_password
  }

  config_nonsensitive = {
    "connector.class"            = "CouchbaseSource"
    "name"                       = "brewpos-orders-source"
    "kafka.auth.mode"            = "KAFKA_API_KEY"
    "couchbase.seed.nodes"       = var.couchbase_seed_nodes
    "couchbase.username"         = var.couchbase_username
    "couchbase.bucket"           = "brew"
    "couchbase.collections"      = "pos.orders"
    "couchbase.topic"            = confluent_kafka_topic.orders_raw.topic_name
    "couchbase.source.handler"   = "com.couchbase.connect.kafka.handler.source.RawJsonSourceHandler"
    "output.data.format"         = "BSON" # raw bytes passed through untouched: the document's JSON as-is
    "couchbase.stream.from"      = "SAVED_OFFSET_OR_NOW"
    "tasks.max"                  = "1"
    "auto.restart.on.user.error" = "true"
  }
}

# ------------------------------------------------------------------------------------------------------------- outputs
# scripts/confluent.py copies these into .env (the variable name is the output name, upper-cased).
output "confluent_bootstrap" {
  value = replace(confluent_kafka_cluster.main.bootstrap_endpoint, "SASL_SSL://", "")
}
output "confluent_connector_key" {
  value = confluent_api_key.kafka["connector"].id
}
output "confluent_connector_secret" {
  value     = confluent_api_key.kafka["connector"].secret
  sensitive = true
}
output "confluent_hq_key" {
  value = confluent_api_key.kafka["hq-bridge"].id
}
output "confluent_hq_secret" {
  value     = confluent_api_key.kafka["hq-bridge"].secret
  sensitive = true
}
output "schema_registry_url" {
  value = data.confluent_schema_registry_cluster.sr.rest_endpoint
}
output "schema_registry_key" {
  value = confluent_api_key.sr_hq.id
}
output "schema_registry_secret" {
  value     = confluent_api_key.sr_hq.secret
  sensitive = true
}
output "confluent_observer_key" {
  value = confluent_api_key.kafka["observer"].id
}
output "confluent_observer_secret" {
  value     = confluent_api_key.kafka["observer"].secret
  sensitive = true
}
output "connect_egress_cidrs" {
  value = sort(distinct([for a in data.confluent_ip_addresses.connect_egress.ip_addresses : a.ip_prefix]))
}
output "couchbase_connector_id" {
  value = one(confluent_connector.couchbase_source[*].id)
}
# scripts/flink.py reads these straight from Terraform state (nothing goes into .env).
output "flink" {
  value = {
    rest_endpoint   = data.confluent_flink_region.region.rest_endpoint
    organization_id = data.confluent_organization.org.id
    environment_id  = confluent_environment.env.id
    catalog         = confluent_environment.env.display_name
    database        = confluent_kafka_cluster.main.display_name
    compute_pool_id = confluent_flink_compute_pool.pool.id
    principal       = confluent_service_account.sa["flink"].id
    api_key         = confluent_api_key.flink.id
  }
}
output "tableflow" {
  value = {
    catalog_endpoint = "https://tableflow.${confluent_kafka_cluster.main.region}.${lower(confluent_kafka_cluster.main.cloud)}.confluent.cloud/iceberg/catalog/organizations/${data.confluent_organization.org.id}/environments/${confluent_environment.env.id}"
    namespace        = confluent_kafka_cluster.main.id
    table            = "orders"
    api_key          = confluent_api_key.tableflow.id
  }
}
output "tableflow_api_secret" {
  value     = confluent_api_key.tableflow.secret
  sensitive = true
}
output "flink_api_secret" {
  value     = confluent_api_key.flink.secret
  sensitive = true
}
output "confluent_flink_pool_id" {
  value = confluent_flink_compute_pool.pool.id
}
output "confluent_schema_registry_id" {
  value = data.confluent_schema_registry_cluster.sr.id
}
output "confluent_environment_id" {
  value = confluent_environment.env.id
}
output "confluent_cluster_id" {
  value = confluent_kafka_cluster.main.id
}
output "service_account_ids" {
  value = { for k, sa in confluent_service_account.sa : k => sa.id }
}
