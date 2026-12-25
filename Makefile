CTL := python3 -B tools/miqdarctl.py

.PHONY: help doctor demo credentials stop sandbox sandbox-clean test-fast verify package rehearse

help:
	@$(CTL) --help

doctor:        ## Read-only look at the tools, memory, ports and load
	@$(CTL) doctor
demo:          ## Start the seeded demonstration on a loopback port
	@$(CTL) demo
credentials:   ## Show the generated local logins
	@$(CTL) credentials
stop:          ## Stop the demonstration and keep its data
	@$(CTL) stop
sandbox:       ## Start or reset a separate, disposable story
	@$(CTL) sandbox
sandbox-clean: ## Delete the sandbox only
	@$(CTL) sandbox-clean
test-fast:     ## Unit and static checks, no container
	@$(CTL) test-fast
verify:        ## Full local verification on a separate database
	@$(CTL) verify
package:       ## Build the public archive from an allowlist
	@$(CTL) package
rehearse:      ## Install the archive from scratch and check it
	@$(CTL) rehearse
