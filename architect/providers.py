"""Provider contracts. These are deliberately inactive until real API adapters are implemented."""
from abc import ABC, abstractmethod

class ProviderNotConfigured(RuntimeError):
    pass

class ProviderAdapter(ABC):
    key="provider"
    @abstractmethod
    def health(self):
        raise NotImplementedError
    @abstractmethod
    def execute(self,payload):
        raise NotImplementedError

class SupplierProvider(ProviderAdapter):
    key="supplier"
    def health(self): return {"status":"not_configured","reason":"No supplier API selected or credentials configured."}
    def execute(self,payload): raise ProviderNotConfigured("Supplier connector is not configured.")

class CommerceProvider(ProviderAdapter):
    key="commerce"
    def health(self): return {"status":"not_configured","reason":"No commerce platform or merchant account configured."}
    def execute(self,payload): raise ProviderNotConfigured("Commerce connector is not configured.")

class SocialProvider(ProviderAdapter):
    key="social"
    def health(self): return {"status":"not_configured","reason":"No social OAuth app or channel permissions configured."}
    def execute(self,payload): raise ProviderNotConfigured("Social publishing connector is not configured.")

class DeploymentProvider(ProviderAdapter):
    key="deployment"
    def health(self): return {"status":"not_configured","reason":"No hosting account, scoped credentials or rollback target configured."}
    def execute(self,payload): raise ProviderNotConfigured("Deployment connector is not configured.")

class CRMProvider(ProviderAdapter):
    key="crm"
    def health(self): return {"status":"not_configured","reason":"No CRM/email provider or consent-aware account configured."}
    def execute(self,payload): raise ProviderNotConfigured("CRM connector is not configured.")
