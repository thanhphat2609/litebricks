// Everything LiteBricks needs in Azure: a master VM, worker VMs, their network, and a storage account.
// create.sh runs this file. Running it again changes only what is different. Guide: docs/infrastructure/azure.md

@description('Short name. It is also the first part of the web address: <name>.<location>.cloudapp.azure.com')
@minLength(3)
@maxLength(16)
param name string

param location string = resourceGroup().location

@description('The public part (.pub) of the SSH key of the deploy. It cannot be changed here later.')
param sshPublicKey string

param adminUser string = 'azureuser'

@description('Who may try to connect over SSH. GitHub has no fixed addresses, so the deploy needs *. Passwords are off.')
param sshFrom string = '*'

@minValue(0)
@maxValue(10)
param workers int = 1

param masterSize string = 'Standard_D4as_v5'
param workerSize string = 'Standard_D4as_v5'
param masterDiskGb int = 64

@description('Large joins and sorts also use the disk of the worker.')
param workerDiskGb int = 128

var subnetPrefix = '10.0.1.0/24'
var masterIp = '10.0.1.10'
var workerIps = [for n in range(0, workers): '10.0.1.${11 + n}']
var vms = concat(['master'], map(range(1, workers), n => 'worker-${n}'))
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

// ---------------------------------------------------------------- storage: tables, notebooks, logs
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: '${name}${substring(uniqueString(resourceGroup().id), 0, 6)}'
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    isHnsEnabled: false
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false // only the identity of the VMs, no key that can leak
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }

  resource blobs 'blobServices' = {
    name: 'default'
    properties: {
      deleteRetentionPolicy: { enabled: true, days: 7 } // deleted or replaced files can be brought back
      containerDeleteRetentionPolicy: { enabled: true, days: 7 }
    }

    resource container 'containers' = {
      name: 'litebricks'
    }
  }
}

// One identity for all VMs. It may read and write blobs in this account, and nothing else in Azure.
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${name}-vm'
  location: location
}

resource blobAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, blobDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------- network
resource masterRules 'Microsoft.Network/networkSecurityGroups@2023-11-01' = {
  name: '${name}-master'
  location: location
  properties: {
    securityRules: [
      {
        name: 'web'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: '*'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRanges: ['80', '443']
        }
      }
      {
        name: 'ssh'
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: sshFrom
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '22'
        }
      }
    ]
  }
}

// No rules of its own: Azure then lets in the other VMs of this network, and nobody from the internet.
resource workerRules 'Microsoft.Network/networkSecurityGroups@2023-11-01' = {
  name: '${name}-worker'
  location: location
}

resource network 'Microsoft.Network/virtualNetworks@2023-11-01' = {
  name: name
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [
      {
        name: 'vms'
        properties: { addressPrefix: subnetPrefix, defaultOutboundAccess: false }
      }
    ]
  }
}

// Workers have a public address only for their way OUT (Docker, Azure Blob). It costs less than a NAT gateway,
// and the rules above let nobody in.
resource publicIps 'Microsoft.Network/publicIPAddresses@2023-11-01' = [
  for (vm, i) in vms: {
    name: '${name}-${vm}'
    location: location
    sku: { name: 'Standard' }
    properties: {
      publicIPAllocationMethod: 'Static'
      dnsSettings: i == 0 ? { domainNameLabel: name } : null
    }
  }
]

resource nics 'Microsoft.Network/networkInterfaces@2023-11-01' = [
  for (vm, i) in vms: {
    name: '${name}-${vm}'
    location: location
    properties: {
      networkSecurityGroup: { id: i == 0 ? masterRules.id : workerRules.id }
      ipConfigurations: [
        {
          name: 'main'
          properties: {
            subnet: { id: network.properties.subnets[0].id }
            privateIPAllocationMethod: 'Static'
            privateIPAddress: i == 0 ? masterIp : workerIps[i - 1]
            publicIPAddress: { id: publicIps[i].id }
          }
        }
      ]
    }
  }
]

// ---------------------------------------------------------------- machines
resource machines 'Microsoft.Compute/virtualMachines@2024-03-01' = [
  for (vm, i) in vms: {
    name: '${name}-${vm}'
    location: location
    identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
    properties: {
      hardwareProfile: { vmSize: i == 0 ? masterSize : workerSize }
      securityProfile: {
        securityType: 'TrustedLaunch'
        uefiSettings: { secureBootEnabled: true, vTpmEnabled: true }
      }
      storageProfile: {
        imageReference: { publisher: 'Canonical', offer: 'ubuntu-24_04-lts', sku: 'server', version: 'latest' }
        osDisk: {
          createOption: 'FromImage'
          diskSizeGB: i == 0 ? masterDiskGb : workerDiskGb
          managedDisk: { storageAccountType: 'Premium_LRS' }
          deleteOption: 'Delete'
        }
      }
      osProfile: {
        computerName: vm
        adminUsername: adminUser
        linuxConfiguration: {
          disablePasswordAuthentication: true
          ssh: { publicKeys: [{ path: '/home/${adminUser}/.ssh/authorized_keys', keyData: sshPublicKey }] }
        }
      }
      networkProfile: { networkInterfaces: [{ id: nics[i].id }] }
    }
  }
]

// ---------------------------------------------------------------- what the deploy from GitHub needs
output masterAddress string = publicIps[0].properties.ipAddress
output domain string = publicIps[0].properties.dnsSettings.fqdn
output workerAddresses string = join(workerIps, ',')
output storageAccount string = storage.name
