classdef TransmitApertureTest < matlab.unittest.TestCase
% Tests that a transmit aperture EchoFrame cannot beamform is refused.
%
% Run from the repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('TransmitApertureTest')"

    methods (Test)
        function aZeroApertureIsRefused(testCase)
            testCase.verifyError( ...
                @() effusive.sequences.configureTransmitSpec(128, 1000, 1, 0, 0, 1540), ...
                'effusive:sequences:transmitApertureTooSmall');
        end

        function aTinyApertureIsRefused(testCase)
            testCase.verifyError( ...
                @() effusive.sequences.configureTransmitSpec(128, 1000, 1, 2, 0, 1540), ...
                'effusive:sequences:transmitApertureTooSmall');
        end

        function theFullApertureIsAccepted(testCase)
            spec = effusive.sequences.configureTransmitSpec(128, 1000, 1, 100, 0, 1540);
            testCase.verifyGreaterThanOrEqual(nnz(spec.apodization), 2);
        end
    end
end
