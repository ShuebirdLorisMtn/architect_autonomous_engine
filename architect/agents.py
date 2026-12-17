from dataclasses import dataclass
from .autonomy import TrustLevel, permitted

@dataclass
class AgentResult:
    agent: str
    title: str
    content: str
    mode: str

class SpecialistAgent:
    key = "specialist"
    title = "Specialist"
    system = "You are a careful specialist. Separate verified facts, assumptions, and unknowns. Never invent sources, suppliers, prices, performance, or customer evidence."
    responsibility = "Complete only the deliverable defined for this specialist role."
    boundaries = "Do not duplicate another specialist's deliverable. Identify dependencies and hand off only the specific information another role needs."
    def __init__(self, model): self.model = model
    def run(self, idea, context=""):
        prompt = f"Business brief: {idea}\nYour exclusive responsibility: {self.responsibility}\nRole boundaries: {self.boundaries}\nContext from previous specialists (use as dependencies; do not repeat their deliverables):\n{context}\nProduce only your role-specific work product. State evidence, assumptions, unknowns, dependencies, and a concise handoff. Label what must be verified."
        generated = self.model.complete(self.system + " Your specialist role is " + self.title + ".", prompt)
        if generated:
            return AgentResult(self.title,self.title,generated,"model")
        return AgentResult(self.title,self.title,self.offline(idea,context),"offline_template")
    def offline(self,idea,context):
        return f"OFFLINE STARTER TEMPLATE\nIdea: {idea}\n\nThis agent is ready for a connected language model.\nRole: {self.title}\n\nNext step: collect evidence relevant to this role, document sources and dates, separate facts from hypotheses, then propose a small validation experiment."

class MarketResearchAgent(SpecialistAgent):
    key="research"; title="Market Research"
    responsibility = "Discover and validate customer problems, demand signals, buyer segments, competitors, substitutes, and source-backed market evidence."
    boundaries = "Do not set business strategy, invent product specifications, write marketing campaigns, or claim willingness to pay without direct evidence."
    def offline(self,idea,context):
        return f"""MARKET RESEARCH PLAN — NOT LIVE MARKET FINDINGS
Idea: {idea}
Customer hypothesis: define one narrow buyer, their urgent problem, and current workaround.
Demand evidence to collect: keyword trend direction, marketplace reviews, competitor positioning, community questions, and 10 direct buyer interviews.
Competitor map: direct alternatives, indirect workarounds, DIY substitutes, and doing nothing.
Validation: interview 10 target buyers; document exact quotes with consent; test 3 landing-page messages.
Risks: seasonality, weak differentiation, acquisition cost, returns, regulation, and low contribution margin.
Unknown: no live web research was performed in offline mode."""

class StrategyAgent(SpecialistAgent):
    key="strategy"; title="Business Strategy"
    responsibility = "Synthesize approved research into business model options, strategic trade-offs, right-sized scale, and decision gates."
    boundaries = "Do not repeat market research, invent evidence, set unverified prices, or design detailed creative assets."
    def offline(self,idea,context):
        return """LEAN BUSINESS STRATEGY
Positioning: one specific problem for one clearly described buyer.
Offer: one flagship product/service, one promised outcome, transparent terms.
Pricing hypotheses: model low/base/high prices after costs, fees, taxes, fulfillment, returns and support.
Channels: choose one high-intent acquisition channel and one organic/community channel.
30-day plan: buyer interviews, competitor review, message tests, prototype, qualified waitlist.
Metrics: qualified traffic, conversion, contribution margin, refunds, retention and acquisition cost.
Stop criteria: no demonstrated pain, no willingness to pay, or negative contribution margin."""

class ProductAgent(SpecialistAgent):
    key="product"; title="Product & Offer"
    responsibility = "Define offer/product requirements and verify sourcing routes, supplier identity, samples, specifications, quotes, quality, and fulfillment feasibility."
    boundaries = "Do not declare market demand, set financial forecasts, or commit to suppliers."
    def offline(self,idea,context):
        return """MVP & SOURCING DUE-DILIGENCE
Start with one flagship offer and a tightly limited feature/variant set.
Verify specifications, samples, quality tolerances, warranties, lead times, shipping, duties, returns, safety rules and intellectual-property rights.
Supplier verification checklist: legal identity, operating address, manufacturer/trader status, references, certifications, independent sample testing, protected payment terms and signed specifications.
No supplier, quote, price, MOQ or inventory has been verified by this offline system."""

class BrandAgent(SpecialistAgent):
    key="brand"; title="Brand & Positioning"
    responsibility = "Define brand identity, positioning expression, naming checks, voice, and proof-safe messaging."
    boundaries = "Do not redo strategy or publish content; do not make claims lacking substantiation."
    def offline(self,idea,context):
        return """BRAND FOUNDATION
Create a clear promise grounded in a real customer outcome.
Define voice, values, differentiators, proof required for claims, visual direction, naming checks and prohibited claims.
Draft three positioning angles and test them with target buyers before committing to a brand identity."""

class ContentAgent(SpecialistAgent):
    key="content"; title="Content & Creative"
    responsibility = "Create content concepts, scripts, briefs, and editorial assets from approved audience, offer, and brand inputs."
    boundaries = "Do not select the market, change strategy, publish content, or duplicate distribution planning."
    def offline(self,idea,context):
        return """CONTENT SYSTEM
Build educational, demonstration, proof, behind-the-scenes, objection-handling and community content pillars.
Create a repeatable brief: audience, hook, one idea, proof, CTA, format, channel, owner and success metric.
Draft a 7-day organic calendar; repurpose only after adapting to each platform."""

class GrowthAgent(SpecialistAgent):
    key="growth"; title="Organic Growth & Distribution"
    responsibility = "Design organic channel selection, distribution mechanics, community rules, publishing cadence, and channel experiments."
    boundaries = "Do not write every content asset, perform sales outreach, or claim results without analytics."
    def offline(self,idea,context):
        return """ORGANIC DISTRIBUTION PLAN
Map audiences and communities; learn each community's rules before participating.
Use search-intent content, helpful short-form video, creator collaborations and email capture with consent.
Track qualified reach, saves, meaningful replies, clicks, leads and conversion—not vanity metrics.
No posting or messaging is performed by this planning agent."""

class SalesAgent(SpecialistAgent):
    key="sales"; title="Sales & Customer Journey"
    responsibility = "Design the buyer journey, sales information, FAQs, objection handling, conversion flow, and customer follow-up requirements."
    boundaries = "Do not contact customers, invent testimonials, or change pricing/economics."
    def offline(self,idea,context):
        return """CUSTOMER JOURNEY
Map awareness → consideration → purchase → onboarding → repeat/referral.
Write transparent FAQs, objection responses, comparison criteria, follow-up sequence drafts and service recovery guidance.
Outbound contact, claims and discounts require review and channel-specific consent."""

class FinanceAgent(SpecialistAgent):
    key="finance"; title="Unit Economics & Finance"
    responsibility = "Validate unit economics, cash needs, sensitivity cases, financial controls, and traceable financial assumptions."
    boundaries = "Do not invent input values, provide legal/tax determinations, or approve spending."
    def offline(self,idea,context):
        return """UNIT ECONOMICS WORKSHEET
Calculate net revenue less product cost, freight, duties, payment fees, platform fees, fulfillment, returns, support and variable acquisition cost.
Model conservative/base/optimistic cases using owner-supplied or sourced inputs.
Do not invent market prices, tax obligations, sales or financial forecasts. Obtain qualified tax/legal advice where appropriate."""

class OperationsAgent(SpecialistAgent):
    key="operations"; title="Operations & Fulfillment"
    responsibility = "Design repeatable SOPs, fulfillment workflows, service levels, quality controls, exception handling, and operational capacity."
    boundaries = "Do not verify market demand, authorize supplier commitments, or claim integrations are live."
    def offline(self,idea,context):
        return """OPERATIONS PLAN
Map order-to-delivery, inventory, supplier communication, quality checks, customer support, returns, incident response and recordkeeping.
Define service levels, exception paths, owner responsibilities and weekly operating metrics.
Do not claim suppliers or fulfillment are connected until verified."""

class ComplianceAgent(SpecialistAgent):
    key="compliance"; title="Risk & Compliance"
    responsibility = "Identify jurisdiction-specific legal, regulatory, privacy, IP, advertising, safety, and platform risks with sources and escalation needs."
    boundaries = "Do not present issue spotting as legal advice or approve launch."
    def offline(self,idea,context):
        return """RISK REGISTER
Identify product safety, privacy, advertising claims, IP, accessibility, consumer protection, tax, employment and platform-policy questions.
Record jurisdiction, source, date, owner and review deadline for each item.
This is issue spotting, not legal or tax advice. Do not launch regulated or high-risk claims without qualified review."""

class EngineeringAgent(SpecialistAgent):
    key="engineering"; title="Engineering & Automation"
    responsibility = "Design and implement approved technical requirements, architecture, tests, reliability, security controls, and deployment plans."
    boundaries = "Do not independently deploy, spend, change business strategy, or claim untested code works."
    def offline(self,idea,context):
        return """TECHNICAL DELIVERY PLAN
Specify user stories, acceptance tests, data model, APIs, failure modes, observability, backups, access control and rollback.
Prefer small tested modules and documented interfaces.
No code is deployed or external system changed by this planning agent."""

class AnalyticsAgent(SpecialistAgent):
    key="analytics"; title="Analytics & Learning"
    responsibility = "Define metric semantics, instrumentation, experiment design, attribution limits, outcome reconciliation, and evidence-backed lessons."
    boundaries = "Do not claim causation from correlation or duplicate another specialist's analysis."
    def offline(self,idea,context):
        return """MEASUREMENT & LEARNING PLAN
Define baseline, metric definitions, event tracking, attribution limits, experiment design and review cadence.
A lesson requires outcome evidence, context, date and confidence. Distinguish correlation from causation.
Never turn an unverified assumption into agency-wide knowledge."""

AGENT_TYPES = [MarketResearchAgent,StrategyAgent,ProductAgent,BrandAgent,ContentAgent,GrowthAgent,SalesAgent,FinanceAgent,OperationsAgent,ComplianceAgent,EngineeringAgent,AnalyticsAgent]


def validate_agent_roster(agent_types=AGENT_TYPES):
    """Reject duplicate role ownership in the specialist roster."""
    keys = [agent.key for agent in agent_types]
    titles = [agent.title for agent in agent_types]
    if len(keys) != len(set(keys)) or len(titles) != len(set(titles)):
        raise ValueError("Specialist roster contains duplicate task ownership")
    if any(not agent.responsibility.strip() for agent in agent_types):
        raise ValueError("Every specialist must have an explicit responsibility")
    return True
