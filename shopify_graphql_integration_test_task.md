# **Integration Developer Technical Task**

**Shopify GraphQL Order Routing Exercise**

**Purpose.** This exercise is intended to simulate the kind of work we do in production: reading platform documentation, designing integration logic, transforming data between systems, and implementing practical API workflows in Python.

# **Scenario**

Orders coming from Shopify must be routed to different warehouse systems depending on the SKUs contained in the order.

This is meant to simulate a real-world middleware integration where order data is retrieved from Shopify, business rules are applied, and the order is then sent to the correct downstream warehouse endpoint.

# **Goal**

Build a small Python integration that retrieves orders from Shopify using the Shopify Admin GraphQL API, determines the correct warehouse for each order based on SKU rules, and prepares or sends the order payload to the appropriate warehouse endpoint.

# **Critical Requirement**

You must use Shopify Admin GraphQL API documentation, not the legacy REST Admin API. Please use the latest available version.

Your implementation should reflect the actual Shopify GraphQL structure you find in the documentation, including the way orders and line items are queried.

Shopify Admin GraphQL API docs: https://shopify.dev/docs/api/admin-graphql

# **Task**

Write a Python solution that does the following:

1. Authenticates to Shopify using the standard Admin API access token approach.  
2. Queries a reasonable subset of orders from Shopify (e.g., recent orders using filters or pagination \- do NOT fetch the entire order history). Retrieves enough order and line item data to evaluate SKU-based routing logic.  
3. Determines which warehouse should receive the order.  
4. Sends, simulates sending, or logs the exact payload that would be sent to the correct warehouse endpoint. It has to align with what that warehouse endpoint expects according to the docs.  
5. For each external API used (Shopify and warehouse endpoints), include:  
* A link to the exact documentation page you referenced  
* The specific query or endpoint you based your implementation on  
* Submissions without clear reference to real documentation will not be considered.

# **Warehouse Routing Rules**

Use the following business logic:

* If any SKU in the order starts with 'EU-' → route the order to the EU warehouse  
* Else if any SKU in the order starts with 'US-' → route the order to the US warehouse  
* If there is an edge case – please do what you think is right and explicitly explain in the code with comments

# **Warehouse Endpoints**

* EU Warehouse: https://developer.shipbob.com/api/channels/get-channels  
* US Warehouse: [https://api.dclcorp.com/](https://api.dclcorp.com/)

# **Technical Expectations**

Your submission should demonstrate clean Python structure and practical integration thinking.

At minimum, your solution should show:

* GraphQL request construction and execution  
* extraction of relevant order and SKU data  
* clear routing logic  
* basic error handling  
* each system API wrapped into a separate class  
* real endpoints and payloads from the warehouses’ documentation  
* Keep the solution focused and practical. Avoid adding unnecessary abstractions, frameworks, or features that are not directly required by the task.

# **Notes**

You may use a development store, mocked credentials, or a documented/sample approach for the Shopify GraphQL call as long as the code clearly reflects the real API format and query structure.

# **Submission**

Please submit:

* a link to a GitHub repository with the code  
* In your README, briefly explain:  
* Why you structured the code the way you did  
* How you would scale this solution in production  
* Any tradeoffs or assumptions you made  
* Real, not AI-generated language is a plus

# **Important** Submissions that appear to be AI-generated without clear understanding of the problem will not be considered.

We are specifically evaluating your reasoning and implementation decisions \- not just working code.

Simple, imperfect, or partially complete solutions written by you are strongly preferred over polished but generic implementations.

Be prepared to explain your code and decisions in detail.

Include one short comment in your code explaining something that was unclear or required interpretation while working on this task.

